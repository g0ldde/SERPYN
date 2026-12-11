"""Открытые сведения о компании из интернета для досье проекта.

Два пути, каждый работает без другого:
  1. чтение страниц — сайт компании и страницы, найденные поиском: из текста берутся только места о компании;
  2. поисковик (Yandex Search API) — находит страницы; если страницу программой читать нельзя (запрет в robots.txt,
     проверка «вы не робот», вход по паролю) или она не ответила, в досье идёт отрывок из поиска и ссылка.
2ГИС, соцсети и YouTube сбор программами запрещают — их страницы не открываются, только отрывок из поиска.
Защита от роботов не обходится никогда. Полные отзывы сотрудник вставляет из своего браузера — parse_reviews().

Поисковику уходят название, сайт и БИН компании и ничего больше. Слова «пирамида», «обманули» на чужой странице —
мнение её автора, а не вывод системы: каждая находка хранит ссылку и ждёт решения сотрудника.
"""
import base64
import hashlib
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from xml.etree import ElementTree

from serpin_tg import sites
from serpin_tg.settings import settings

log = logging.getLogger("serpin.osint")
UA = "PageReader/1.0"  # честно: это программа, а не браузер; имя системы владельцам сайтов не сообщаем
MAX_BYTES = 2_000_000
MAX_PAGES = 25  # чужих страниц за один сбор
PAUSE = 1.0  # секунд между обращениями к одному сайту
SEARCH_URL = "https://searchapi.api.cloud.yandex.net/v2/web/search"

SOCIAL = {"instagram.com": "Instagram", "tiktok.com": "TikTok", "facebook.com": "Facebook", "fb.com": "Facebook", "vk.com": "VK", "vk.ru": "VK", "ok.ru": "Одноклассники",
          "youtube.com": "YouTube", "youtu.be": "YouTube", "threads.com": "Threads", "threads.net": "Threads", "t.me": "Telegram", "x.com": "X", "twitter.com": "X", "linkedin.com": "LinkedIn"}
MAPS = {"2gis.kz": "2ГИС", "2gis.ru": "2ГИС", "2gis.com": "2ГИС", "flamp.ru": "Flamp"}
REVIEWS = {"otzovik.com", "irecommend.ru", "otzyvru.com", "otzyv.pro", "yell.ru", "zoon.ru", "trustpilot.com", "scamadviser.com", "vklader.com", "banki.ru"}
OFFICIAL = ("gov.kz", "afsa.kz", "myafsa.com", "cbr.ru", "nationalbank.kz", "adilet.zan.kz")
NEWS = {"tengrinews.kz", "nur.kz", "zakon.kz", "inform.kz", "kapital.kz", "kursiv.media", "informburo.kz", "kazpravda.kz", "ulysmedia.kz", "orda.kz", "kt.kz", "sputnik.kz", "azattyq.org"}
NEVER_READ = tuple(SOCIAL) + tuple(MAPS) + ("google.com", "yandex.ru", "yandex.kz")

# слова, ради которых страницу стоит показать сотруднику первой
WORRY = [("пирамида", r"пирамид|pyramid scheme|ponzi"), ("мошенничество", r"мошен+ич|мошен+ик|алаяқ|scam|скам\b|лохотрон"), ("обман", r"обман|развод\b|кидал|алда(?:ды|п|у)"),
         ("не выводят деньги", r"не\s+(?:могу\s+)?(?:выв[оe]д|выплач|возвращ|отда[юё]т)\w*|вывод\w*\s+(?:\w+\s+)?(?:заблокир|закры|не\s+работ)|ақша\w*\s+(?:\w+\s+)?(?:бермей|қайтармай|шықпай)"),
         ("нет лицензии", r"(?:без|нет|отсутств\w+)\s+лицензи|лицензия\w*\s+жоқ")]
WORRY = [(k, re.compile(p, re.I)) for k, p in WORRY]
CHALLENGE = re.compile(r"servicepipe\.|js-challenge|cf-challenge|challenge-platform|<title>\s*(?:just a moment|attention required|ddos-guard)|вы не робот\?|smartcaptcha|/showcaptcha", re.I)
CONTEXT = re.compile(r"компани|тоо\b|llp\b|инвест|партн[её]р|вклад|депозит|заработ|доход|отзыв|пікір|лицензи|казахстан|қазақстан|криптовалют|сетев|млм|mlm", re.I)


# ── Текст ────────────────────────────────────────────────────────────────────
def norm(s: str | None) -> str:
    return " ".join(re.findall(r"[0-9a-zа-яәғқңөұүһі]+", (s or "").lower().replace("ё", "е")))


def short_name(s: str | None) -> str:
    """Название без формы собственности и кавычек: ТОО «Ромашка» → Ромашка."""
    s = re.sub(r"[«»\"“”„]", " ", s or "")
    s = re.sub(r"(?i)(?<!\w)(?:тоо|ао|ооо|ип|жшс|ақ|llp|llc|ltd|inc|limited)(?!\w)\.?", " ", s)
    return re.sub(r"\s+", " ", s).strip(" .,")


def has(text_norm: str, name: str) -> bool:
    n = norm(name)
    return bool(n) and f" {n} " in f" {text_norm} "


def worries(text: str) -> list[str]:
    return [k for k, rx in WORRY if rx.search(text)]


def excerpts(text: str, names: list[str], limit: int = 3) -> list[str]:
    """Места страницы о компании: сначала со словами из WORRY, затем просто с названием. Каждый — до 400 знаков."""
    parts = [p.strip() for p in re.split(r"\n+", text) if len(p.strip()) >= 25]
    near = [any(has(norm(p), n) for n in names) for p in parts]
    scored = []
    for i, p in enumerate(parts):
        w = bool(worries(p))
        close = any(near[max(0, i - 2):i + 3])  # отзыв обычно не повторяет название — оно в соседней строке
        if (w and close) or near[i]:
            scored.append((0 if w and close else 1, i, p))
    out = []
    for _, _, p in sorted(scored)[:limit]:
        if len(p) > 400:
            hit = next((m.start() for _, rx in WORRY if (m := rx.search(p))), 0)
            a = max(0, hit - 180)
            p = ("…" if a else "") + p[a:a + 400].strip() + "…"
        out.append(p)
    return out


# ── Компания ─────────────────────────────────────────────────────────────────
def company(project: dict) -> dict:
    names = []
    for n in (project.get("name"), project.get("legal_name")):
        s = short_name(n)
        if len(norm(s)) >= 3 and norm(s) not in [norm(x) for x in names]:
            names.append(s)
    phones = {p[-10:] for v in (project.get("fields") or {}).values() if len(p := re.sub(r"\D", "", str(v))) == 11 and p[0] in "78"}
    b = re.search(r"\d{12}", str(project.get("bin") or ""))
    return {"names": names, "domain": sites.host_of(project["domain"]) if project.get("domain") else None, "bin": b.group(0) if b else None, "phones": phones}


def match(c: dict, text: str, url: str = "") -> str | None:
    """Та ли это компания: exact — совпал сайт, БИН или телефон; likely — название рядом со словами о деньгах и бизнесе; name — только название."""
    host = host_of(url)
    if c["domain"] and (same_site(host, c["domain"]) or re.search(rf"(?<![\w-]){re.escape(c['domain'])}(?![\w-])", text, re.I)):
        return "exact"
    if c["bin"] and c["bin"] in text:
        return "exact"
    digits = re.sub(r"[\s()\-]", "", text)
    if any(p in digits for p in c["phones"]):
        return "exact"
    t = norm(text)
    if not any(has(t, n) for n in c["names"]):
        return None
    return "likely" if CONTEXT.search(text) else "name"


def queries(c: dict) -> list[str]:
    out = []
    for i, n in enumerate(c["names"][:2]):
        q = f'"{n}"'
        out += [f"{q} отзывы", f"{q} финансовая пирамида", f"{q} не выводят деньги", f"{q} лицензия АРРФР"]
        if i == 0:
            out += [f"{q} қаржы пирамидасы", f"{q} пікірлер", f"{q} site:2gis.kz", f"{q} site:instagram.com", f"{q} site:tiktok.com", f"{q} site:facebook.com"]
    if c["domain"]:
        out += [f'"{c["domain"]}" отзывы']
    if c["bin"]:
        out += [f'"{c["bin"]}"']
    return out


# ── Адреса ───────────────────────────────────────────────────────────────────
def host_of(url: str | None) -> str:
    h = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return re.sub(r"^(?:www|m|mobile)\.", "", h)


def same_site(host: str, root: str) -> bool:
    return host == root or host.endswith("." + root)


def _in(host: str, roots) -> str | None:
    return next((r for r in roots if same_site(host, r)), None)


def kind_of(url: str, title: str, c: dict) -> tuple[str, str]:
    """(вид находки, площадка)."""
    h = host_of(url)
    if c["domain"] and same_site(h, c["domain"]):
        return "site", h
    if r := _in(h, SOCIAL):
        return "social", SOCIAL[r]
    if r := _in(h, MAPS):
        return "review", MAPS[r]
    if _in(h, REVIEWS) or re.search(r"отзыв|пікір|review", title or "", re.I):
        return "review", h
    if _in(h, OFFICIAL):
        return "official", h
    if _in(h, NEWS) or re.search(r"/(?:news|novosti|zhanalyqtar)/", url):
        return "news", h
    return "other", h


def clean_url(url: str) -> str:
    """Без якоря и рекламных меток — чтобы одна страница не попадала в досье дважды."""
    u = urllib.parse.urlsplit(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query) if not re.match(r"utm_|fbclid|gclid|yclid|igsh", k)]
    return urllib.parse.urlunsplit((u.scheme, u.netloc.lower(), u.path, urllib.parse.urlencode(q), ""))


# ── Путь 1: чтение страниц ───────────────────────────────────────────────────
class CantRead(Exception):
    """Страницу программой прочитать нельзя: текст — причина для сотрудника."""


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check(newurl)  # до перехода: и внутренняя сеть, и площадки, которые не читаем
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check(url: str) -> None:
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise CantRead("не адрес страницы")
    if _in(host_of(url), NEVER_READ):
        raise CantRead("площадка запрещает сбор программами")
    if not sites._public(u.hostname):
        raise CantRead("адрес не найден")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and (h := dict(attrs).get("href")):
            self.links.append(h)


class Reader:
    """Читает страницы вежливо: robots.txt, пауза между обращениями к сайту, при любом отказе — не настаивает."""

    lang = "ru,kk;q=0.9"

    def __init__(self, pause: float = PAUSE):
        self.pause, self.last, self.robots, self.closed = pause, {}, {}, {}
        self.opener = urllib.request.build_opener(_Redirects())

    def _open(self, url: str, kind: str = "text/html,*/*;q=0.5") -> tuple[int, str, str]:
        check(url)
        h = host_of(url)
        wait = self.last.get(h, 0) + self.pause - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            with self.opener.open(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": kind, "Accept-Language": self.lang}), timeout=20) as r:
                if "html" in kind and not re.search(r"html|text/plain", r.headers.get("Content-Type") or "text/html"):
                    raise CantRead("это файл, а не страница")
                raw = r.read(MAX_BYTES)
                cs = r.headers.get_content_charset() or (re.search(rb'charset=["\']?([\w-]+)', raw[:4000]) or [None, b"utf-8"])[1].decode()
                try:
                    return r.status, r.geturl(), raw.decode(cs, "replace")
                except LookupError:
                    return r.status, r.geturl(), raw.decode("utf-8", "replace")
        finally:
            self.last[h] = time.monotonic()

    def allowed(self, url: str) -> bool:
        """robots.txt: нет файла — можно; сайт его не отдаёт (403, ошибка) — считаем, что нельзя."""
        u = urllib.parse.urlsplit(url)
        base = f"{u.scheme}://{u.netloc}"
        if base not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                _, _, body = self._open(base + "/robots.txt", "text/plain")
                rp.parse([] if "<html" in body[:500].lower() else body.splitlines())
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 429) or e.code >= 500:
                    rp.disallow_all = True
                else:
                    rp.allow_all = True
            self.robots[base] = rp
        rp = self.robots[base]
        rp.modified()  # без отметки времени robotparser запрещает всё
        return rp.can_fetch(UA, url)

    def read(self, url: str) -> dict:
        """{url, title, text, links}. Не получилось — CantRead с причиной; тот же сайт в этом сборе больше не трогаем."""
        h = host_of(url)
        if h in self.closed:
            raise CantRead(self.closed[h])
        try:
            check(url)
            if not self.allowed(url):
                raise CantRead("сайт запрещает сбор программами (robots.txt)")
            status, final, html = self._open(url)
        except CantRead as e:
            if "robots" in str(e) or "запрещает" in str(e):
                self.closed.setdefault(h, str(e))
            raise
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429, 503):
                self.closed[h] = "сайт не пускает программы"
                raise CantRead(self.closed[h]) from None
            raise CantRead(f"сайт ответил {e.code}") from None
        except Exception as e:  # noqa: BLE001 — сеть, сертификат, битый ответ
            log.info("%s: %s", h, e)
            raise CantRead("сайт не ответил") from None
        if CHALLENGE.search(html[:20000]):
            self.closed[h] = "сайт проверяет, не робот ли это"
            raise CantRead(self.closed[h])
        title, text = sites.page_text(html)
        p = _Links()
        p.feed(html)
        return {"url": final, "title": title, "text": text, "links": [urllib.parse.urljoin(final, x) for x in p.links]}


# ── Путь 2: поисковик ────────────────────────────────────────────────────────
class SearchOff(Exception):
    """Поиск недоступен: текст — причина для сотрудника."""


def search_ready() -> bool:
    return bool(settings.YANDEX_SEARCH_KEY and settings.YANDEX_FOLDER_ID)


def parse_search(xml: bytes) -> list[dict]:
    root = ElementTree.fromstring(xml)
    err = root.find(".//response/error")
    if err is not None:
        if err.get("code") == "15":  # ничего не найдено
            return []
        raise SearchOff("Яндекс: " + " ".join("".join(err.itertext()).split())[:150])
    out = []
    for d in root.iter("doc"):
        def get(tag):
            x = d.find(tag)
            return " ".join("".join(x.itertext()).split()) if x is not None else ""
        snippet = " … ".join(" ".join("".join(p.itertext()).split()) for p in d.findall("./passages/passage")) or get("headline")
        m = re.match(r"(\d{4})(\d\d)(\d\d)", get("modtime"))
        if get("url"):
            out.append({"url": get("url"), "title": get("title"), "snippet": snippet, "date": "-".join(m.groups()) if m else None})
    return out


def search(query: str) -> list[dict]:
    body = {"query": {"searchType": "SEARCH_TYPE_KK", "queryText": query[:400]}, "groupSpec": {"groupMode": "GROUP_MODE_FLAT", "groupsOnPage": "10", "docsInGroup": "1"},
            "maxPassages": "4", "l10n": "LOCALIZATION_RU", "folderId": settings.YANDEX_FOLDER_ID, "responseFormat": "FORMAT_XML"}
    req = urllib.request.Request(SEARCH_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Api-Key {settings.YANDEX_SEARCH_KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return parse_search(base64.b64decode(json.loads(r.read())["rawData"]))
    except urllib.error.HTTPError as e:
        why = {400: "запрос отклонён — проверьте YANDEX_FOLDER_ID", 401: "ключ не принят — проверьте YANDEX_SEARCH_KEY", 403: "нет доступа — проверьте ключ, каталог и оплату",
               429: "исчерпан лимит запросов"}.get(e.code, f"ответ {e.code}")
        raise SearchOff("Яндекс: " + why) from None
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError, ElementTree.ParseError) as e:
        raise SearchOff(f"Яндекс не ответил ({type(e).__name__})") from None


# ── Сайт компании ────────────────────────────────────────────────────────────
ABOUT = re.compile(r"contact|kontakt|about|o-nas|o-kompanii|oferta|offer|legal|terms|rekvizit|байланыс", re.I)


def first_archived(domain: str) -> str | None:
    """Дата первой копии сайта в web.archive.org."""
    q = urllib.parse.urlencode({"url": domain, "output": "json", "limit": "1", "fl": "timestamp"})
    try:
        with urllib.request.urlopen(urllib.request.Request("https://web.archive.org/cdx/search/cdx?" + q, headers={"User-Agent": UA}), timeout=30) as r:
            t = json.loads(r.read() or b"[]")[1][0]
        return f"{t[:4]}-{t[4:6]}-{t[6:8]}"
    except Exception as e:  # noqa: BLE001 — архив часто перегружен, досье без него обходится
        log.info("web.archive.org: %s", e)
        return None


def site_info(c: dict, reader: Reader) -> tuple[list[dict], str | None]:
    """Сайт компании: возраст, контакты, БИН, ссылки на соцсети. (находки, почему не прочитан)."""
    d, out, why = c["domain"], [], None
    facts, socials, pages = [], {}, []
    age, old = sites.domain_age(d), first_archived(d)
    if age.get("domain_created"):
        days = (date.today() - age["domain_created"]).days
        facts.append(f"домен зарегистрирован {age['domain_created']:%d.%m.%Y}" + (f" ({days} дн. назад — моложе 180 дней)" if days < 180 else ""))
    if old:
        facts.append(f"первая копия в веб-архиве — {datetime.fromisoformat(old):%d.%m.%Y}")
    try:
        try:
            home = reader.read(f"https://{d}/")
        except CantRead as e:
            if str(e) != "сайт не ответил":
                raise
            home = reader.read(f"http://{d}/")
        pages.append(home)
        more = list(dict.fromkeys(clean_url(x) for x in home["links"] if x.startswith("http") and same_site(host_of(x), d) and ABOUT.search(urllib.parse.urlsplit(x).path)))
        for u in more[:3]:
            try:
                pages.append(reader.read(u))
            except CantRead:
                pass
    except CantRead as e:
        why = str(e)
    body = "\n".join(p["text"] for p in pages)
    bins = list(dict.fromkeys(re.findall(r"(?:БИН|БСН|BIN|ИИН)\D{0,12}(\d{12})(?!\d)", body, re.I)))
    phones = list(dict.fromkeys("+7" + re.sub(r"\D", "", m)[-10:] for m in re.findall(r"(?<!\d)(?:\+?7|8)[\s(\-]*7\d\d[\s)\-]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}(?!\d)", body)))
    mails = list(dict.fromkeys(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]*\w", body)))
    facts += [f"{k}: {', '.join(v[:4])}" for k, v in (("БИН на сайте", bins), ("телефоны", phones), ("e-mail", mails)) if v]
    if pages and not bins and not re.search(r"лицензи[яию]\s*(?:№|от|на)|license\s*(?:no|№)", body, re.I):
        facts.append("БИН и номер лицензии на прочитанных страницах не найдены")
    out.append({"kind": "site", "source": d, "url": f"https://{d}/", "title": pages[0]["title"] if pages and pages[0]["title"] else d,
                "excerpts": facts or ["сведений о сайте получить не удалось"], "worries": [], "match": "exact", "via": "page" if pages else "registry", "date": None, "note": why})
    for x in (x for p in pages for x in p["links"]):
        r = _in(host_of(x), SOCIAL)
        path = urllib.parse.urlsplit(x).path.strip("/")
        if r and path and not re.match(r"(?:share|sharer|intent|dialog|plugins)\b", path):
            socials.setdefault(clean_url(x), SOCIAL[r])
    for u, name in list(socials.items())[:15]:
        out.append({"kind": "social", "source": name, "url": u, "title": f"{name}: {urllib.parse.unquote(urllib.parse.urlsplit(u).path.strip('/'))[:80]}",
                    "excerpts": ["ссылка стоит на сайте компании"], "worries": [], "match": "exact", "via": "page", "date": None, "note": None})
    return out, why


# ── Сбор ─────────────────────────────────────────────────────────────────────
RANK = {"exact": 0, "likely": 1, "name": 2}


def finding_key(url: str) -> str:
    return hashlib.sha1(re.sub(r"^https?://(?:www\.|m\.)?", "", clean_url(url)).rstrip("/").encode()).hexdigest()[:20]


def collect(project: dict, progress=None, reader: Reader | None = None, find=None) -> dict:
    """Всё о компании из открытых источников → {findings, search, search_note, pages, snippets}. progress(текст) — ход для сайта."""
    tell, reader, c = progress or (lambda *_: None), reader or Reader(), company(project)
    if not c["names"] and not c["domain"]:
        raise ValueError("в досье нет ни названия, ни сайта компании")
    out, res = {}, {"search": "ok", "search_note": None, "pages": 0, "snippets": 0, "site_note": None}

    def add(f: dict) -> None:
        k = finding_key(f["url"])
        if k not in out or RANK[f["match"]] < RANK[out[k]["match"]]:
            out[k] = {**f, "key": k}

    if c["domain"]:
        tell(f"Читаю сайт {c['domain']}")
        found, res["site_note"] = site_info(c, reader)
        for f in found:
            add(f)
    hits: dict = {}
    if find is None and not search_ready():
        res["search"], res["search_note"] = "no_key", "Поиск не подключён: впишите YANDEX_SEARCH_KEY и YANDEX_FOLDER_ID в tg/.env"
    else:
        qs = queries(c)
        for i, q in enumerate(qs):
            tell(f"Ищу в интернете: запрос {i + 1} из {len(qs)}")
            try:
                for h in (find or search)(q):
                    k = finding_key(h["url"])
                    if k in hits:
                        hits[k]["snippet"] += " … " + h["snippet"] if h["snippet"] not in hits[k]["snippet"] else ""
                    else:
                        hits[k] = dict(h)
            except SearchOff as e:  # что нашлось до сбоя — сохраняем
                res["search"], res["search_note"] = "error", str(e)
                break
    cards, read = [], 0
    for h in hits.values():
        m = match(c, f"{h['title']}\n{h['snippet']}", h["url"])
        cards.append((not worries(h["title"] + " " + h["snippet"]), RANK.get(m, 3), h, m))
    cards.sort(key=lambda x: x[:2])  # тревожное и точное читаем первым: страниц за сбор — не больше MAX_PAGES
    for n, (_, _, h, m) in enumerate(cards):
        kind, source = kind_of(h["url"], h["title"], c)
        if kind == "site":  # сайт компании уже прочитан выше
            continue
        f = {"kind": kind, "source": source, "url": clean_url(h["url"]), "title": h["title"] or source, "date": h["date"], "note": None}
        page = None
        if not _in(host_of(h["url"]), NEVER_READ) and read < MAX_PAGES:
            tell(f"Читаю страницы: {n + 1} из {len(cards)}")
            read += 1
            try:
                page = reader.read(h["url"])
            except CantRead as e:
                f["note"] = str(e)
        elif _in(host_of(h["url"]), NEVER_READ):
            f["note"] = "площадка запрещает сбор программами"
        quotes = []
        if page:
            quotes = excerpts(page["text"], c["names"] + ([c["domain"]] if c["domain"] else []))
            pm = match(c, f"{page['title']}\n{page['text']}", h["url"])
            m = min((x for x in (m, pm) if x), key=RANK.get, default=None)
        if quotes:
            f["via"] = "page"
        elif h["snippet"]:  # запасной путь: отрывок из поиска
            quotes = [h["snippet"][:500]]
            f["via"] = "search"
            if page:
                f["note"] = "на самой странице названия нет: показан отрывок из поиска"
        if m and quotes:  # страница не про эту компанию — в досье не нужна
            res["pages" if f["via"] == "page" else "snippets"] += 1
            add({**f, "match": m, "excerpts": quotes, "worries": worries(" ".join([f["title"], *quotes]))})
    res["findings"] = sorted(out.values(), key=lambda f: (not f["worries"], RANK[f["match"]]))
    return res


# ── Отзывы, вставленные сотрудником ──────────────────────────────────────────
MONTHS = {m: i for i, ms in enumerate((("января", "қаңтар"), ("февраля", "ақпан"), ("марта", "наурыз"), ("апреля", "сәуір"), ("мая", "мамыр"), ("июня", "маусым"), ("июля", "шілде"),
                                       ("августа", "тамыз"), ("сентября", "қыркүйек"), ("октября", "қазан"), ("ноября", "қараша"), ("декабря", "желтоқсан")), 1) for m in ms}
DAY = re.compile(rf"^(?:(\d{{1,2}})\s+({'|'.join(MONTHS)})(?:\s+(\d{{4}}))?|(\d{{1,2}})\.(\d\d)\.(\d{{4}})|(сегодня|бүгін|вчера|кеше))(?:\s*г\.?)?(?:,?\s*(?:отредактирован\w*|өзгертілген|в \d\d?:\d\d|\d\d?:\d\d))*$", re.I)
NOISE = re.compile(r"^(?:\d+\s+(?:отзыв|фото|оцен|пікір|подписчик)\w*(?:[,·\s]+\d+\s+\w+)*|(?:это\s+)?полезно\??(?:\s*\d+)?|пайдалы\??(?:\s*\d+)?|ответить|жауап беру|поделиться|бөлісу|пожаловаться|"
                   r"читать (?:целиком|полностью|дальше)|толығырақ|показать (?:ещё|еще).*|загрузить ещё.*|знаток города.*|\d+)$", re.I)
REPLY = re.compile(r"^(?:официальный ответ|ответ (?:компании|владельца|организации)|ресми жауап)", re.I)


def _day(m: re.Match, today: date) -> str | None:
    d, mon, y, d2, m2, y2, word = m.groups()
    try:
        if word:
            return str(today - timedelta(days=word.lower() in ("вчера", "кеше")))
        if d2:
            return str(date(int(y2), int(m2), int(d2)))
        r = date(int(y or today.year), MONTHS[mon.lower()], int(d))
        return str(r if y or r <= today else r.replace(year=r.year - 1))
    except ValueError:
        return None


def parse_reviews(text: str, today: date | None = None) -> list[dict]:
    """Скопированная страница отзывов → [{author, date, text}]. Граница отзыва — строка с датой, автор — над ней.
    Ответы компании не берутся. Дат не нашлось — вся вставка одной записью, ничего не теряется."""
    today = today or date.today()
    lines = [x for x in (re.sub(r"\s+", " ", l).strip() for l in text.splitlines()) if x]
    marks = [(i, m) for i, l in enumerate(lines) if (m := DAY.match(l))]
    if not marks:
        t = "\n".join(x for x in lines if not NOISE.match(x)).strip()
        return [{"author": None, "date": None, "text": t[:5000]}] if len(t) >= 10 else []

    def head(i: int) -> tuple[int, str | None]:
        """Где начинается шапка отзыва с датой в строке i: счётчики и имя автора над ней."""
        j = i - 1
        while j >= 0 and NOISE.match(lines[j]):
            j -= 1
        if j >= 0 and not DAY.match(lines[j]) and len(lines[j]) <= 60:
            return j, lines[j]
        return i, None
    out = []
    for n, (i, m) in enumerate(marks):
        start, author = head(i)
        end = head(marks[n + 1][0])[0] if n + 1 < len(marks) else len(lines)
        if (author and REPLY.match(author)) or (start > 0 and REPLY.match(lines[start - 1])):
            continue  # это ответ компании, а не отзыв
        body = []
        for l in lines[i + 1:max(end, i + 1)]:
            if REPLY.match(l):
                break
            if not NOISE.match(l):
                body.append(l)
        t = "\n".join(body).strip()
        if t:
            out.append({"author": author, "date": _day(m, today), "text": t[:5000]})
    return out


def review_findings(text: str, url: str, source: str, today: date | None = None) -> list[dict]:
    out = []
    for r in parse_reviews(text, today):
        k = hashlib.sha1(f"{source}|{norm(r['author'])}|{norm(r['text'])}".encode()).hexdigest()[:20]
        out.append({"key": k, "kind": "review", "source": source, "url": url, "title": f"Отзыв: {r['author']}" if r["author"] else "Отзыв", "author": r["author"], "date": r["date"],
                    "excerpts": [r["text"]], "worries": worries(r["text"]), "match": "exact", "via": "staff", "note": None})
    return out
