"""Сайты проектов (ТЗ п. 2.6: «сведения о доменах», «история изменения доступной информации»; модель риска R10).

Какие сайты: домены из сообщений с признаками, домены досье проектов и страницы-«сайты» из раздела соцсетей.
Что сохраняется (таблица site_snapshots на сервере): заголовок, видимый текст, его хеш, что изменилось с прошлого снимка,
дата регистрации домена (RDAP, для .kz/.қаз — WHOIS nic.kz). Скрипты сайта не выполняются — берётся только HTML.
Изменение сайта и молодой домен (<180 дней) дают уведомление (alerts).
"""
import difflib
import hashlib
import ipaddress
import json
import logging
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from serpin_tg import alerts, control, mirror
from serpin_tg.models import Identifier, IdentifierOccurrence, Message
from serpin_tg.settings import settings

log = logging.getLogger("serpin.sites")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MAX_BYTES = 2_000_000
# соцсети, мессенджеры, видео- и созвон-сервисы, сокращатели, биржи и кошельки — это не сайты проектов,
# и то, что два чата ими пользуются, не означает связи между ними (тот же список — COMMON_HOST в web/app.js)
SKIP = re.compile(r"(^|\.)(t\.me|telegram\.(me|org)|telegra\.ph|wa\.me|whatsapp\.com|youtube\.com|youtu\.be|instagram\.com|facebook\.com|fb\.com|"
                  r"tiktok\.com|vk\.(com|ru)|vkontakte\.ru|ok\.ru|dzen\.ru|x\.com|twitter\.com|google\.[a-z.]+|goo\.gl|bit\.ly|clck\.ru|apple\.com|play\.google\.com|"
                  r"linktr\.ee|yandex\.[a-z]+|gov\.kz|egov\.kz|wikipedia\.org|zoom\.us|discord\.(gg|com)|teams\.microsoft\.com|mail\.ru|"
                  r"binance\.com|bybit\.com|uniswap\.org|metamask\.io|trustwallet\.com|tronscan\.org|etherscan\.io|bscscan\.com|coinmarketcap\.com|capcut(?:share)?\.com)$", re.I)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.title = ""
        self._in_title = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "section", "article", "footer", "header"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template") and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def page_text(html: str) -> tuple[str, str]:
    p = _Text()
    p.feed(html)
    lines = [re.sub(r"\s+", " ", x).strip() for x in "".join(p.parts).split("\n")]
    return re.sub(r"\s+", " ", p.title).strip()[:300], "\n".join(x for x in lines if x)


def _public(host: str) -> bool:
    """Только публичные адреса: не ходим во внутреннюю сеть."""
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except (socket.gaierror, ValueError):
        return False


def fetch(domain: str) -> dict:
    """Главная страница: https, затем http. {http_status, url, title, text} или {error}."""
    if not _public(domain):
        return {"error": "домен не найден в DNS или ведёт во внутреннюю сеть"}
    last = None
    for scheme in ("https", "http"):
        url = f"{scheme}://{domain}/"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*;q=0.5", "Accept-Language": "ru,kk;q=0.9"})
            with urllib.request.urlopen(req, timeout=20) as r:
                final = urllib.parse.urlparse(r.geturl()).hostname or domain
                if not _public(final):
                    return {"error": "перенаправление во внутреннюю сеть"}
                raw = r.read(MAX_BYTES)
                charset = r.headers.get_content_charset() or (re.search(rb'charset=["\']?([\w-]+)', raw[:4000]) or [None, b"utf-8"])[1].decode()
                title, body = page_text(raw.decode(charset, "replace"))
                return {"http_status": r.status, "url": r.geturl(), "title": title, "text": body[:50000]}
        except urllib.error.HTTPError as e:
            return {"http_status": e.code, "url": url, "error": f"сайт ответил {e.code}"}
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {str(e)[:150]}"
    return {"error": last or "нет ответа"}


def _whois_kz(domain: str) -> dict:
    with socket.create_connection(("whois.nic.kz", 43), timeout=15) as s:
        s.sendall((domain + "\r\n").encode())
        raw = b""
        while chunk := s.recv(4096):
            raw += chunk
    t = raw.decode("utf-8", "replace")
    out = {}
    m = re.search(r"Domain created:\s*(\d{4}-\d{2}-\d{2})", t)
    if m:
        out["domain_created"] = date.fromisoformat(m.group(1))
    m = re.search(r"Current Registar:\s*(.+)", t) or re.search(r"Registrar:\s*(.+)", t)
    if m:
        out["registrar"] = m.group(1).strip()[:200]
    return out


def domain_age(domain: str) -> dict:
    """Дата регистрации домена и регистратор. Пусто — если реестр зоны не отвечает."""
    root = ".".join(domain.split(".")[-2:]) if not re.search(r"\.(com|org|net|gov|edu)\.kz$", domain) else ".".join(domain.split(".")[-3:])
    try:
        if root.endswith((".kz", ".xn--80ao21a")):
            return _whois_kz(root)
        req = urllib.request.Request(f"https://rdap.org/domain/{root}", headers={"User-Agent": UA, "Accept": "application/rdap+json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read())
        out = {}
        for ev in d.get("events", []):
            if ev.get("eventAction") == "registration" and ev.get("eventDate"):
                out["domain_created"] = date.fromisoformat(ev["eventDate"][:10])
        for ent in d.get("entities", []):
            if "registrar" in (ent.get("roles") or []):
                card = ent.get("vcardArray", [None, []])[1]
                name = next((x[3] for x in card if x and x[0] == "fn"), None)
                if name:
                    out["registrar"] = str(name)[:200]
        return out
    except Exception as e:  # noqa: BLE001
        log.info("Возраст домена %s не получен: %s", root, e)
        return {}


def host_of(value: str) -> str | None:
    v = value.strip().lower()
    if "://" not in v:
        v = "http://" + v
    h = urllib.parse.urlparse(v).hostname
    if not h or "." not in h or SKIP.search(h) or re.fullmatch(r"[\d.]+", h):
        return None
    return h[4:] if h.startswith("www.") else h


def domains(db: Session) -> list[str]:
    """Домены из сообщений с признаками (локально) и из досье на сервере."""
    found: dict[str, int] = {}
    rows = db.execute(select(Identifier.kind, Identifier.value_normalized)
                      .join(IdentifierOccurrence, IdentifierOccurrence.identifier_id == Identifier.id)
                      .join(Message, Message.id == IdentifierOccurrence.message_id)
                      .where(Identifier.kind.in_(("domain", "url", "referral_link")), Message.msg_class.in_(alerts.SUSPICIOUS)))
    for _, v in rows:
        h = host_of(v)
        if h:
            found[h] = found.get(h, 0) + 1
    if control.enabled():
        try:
            with control._eng().connect() as c:
                for (v,) in c.execute(text(f"select domain from {control._t('projects')} where coalesce(domain, '') <> ''")):
                    h = host_of(v)
                    if h:
                        found[h] = found.get(h, 0) + 1000  # досье — первыми
                for (v,) in c.execute(text(f"select url from {control._t('social_sources')} where platform = 'website' and coalesce(url, '') <> ''")):
                    h = host_of(v)
                    if h:
                        found[h] = found.get(h, 0) + 1000
        except Exception as e:  # noqa: BLE001
            log.warning("Домены досье недоступны: %s", e)
    return sorted(found, key=lambda h: -found[h])


def diff_summary(old: str, new: str) -> str:
    a, b = old.splitlines(), new.splitlines()
    added = [x[1:] for x in difflib.unified_diff(a, b, lineterm="", n=0) if x.startswith("+") and not x.startswith("+++")]
    removed = [x[1:] for x in difflib.unified_diff(a, b, lineterm="", n=0) if x.startswith("-") and not x.startswith("---")]
    parts = [f"добавлено строк: {len(added)}, удалено: {len(removed)}"]
    parts += [f"+ {x[:200]}" for x in added[:5]] + [f"− {x[:200]}" for x in removed[:5]]
    return "\n".join(parts)


def run(db: Session, limit: int | None = None, force: bool = False) -> dict:
    """Снимки сайтов, которые не снимались SITES_EVERY_HOURS часов. Нужен сервер: снимки живут в site_snapshots."""
    if not control.enabled():
        return {"error": "нет сервера БД (DATABASE_URL)"}
    limit = limit or settings.SITES_PER_RUN
    eng, t = control._eng(), control._t
    with eng.connect() as c:
        last = {d: (at, h, txt, created) for d, at, h, txt, created in c.execute(text(
            f"select distinct on (domain) domain, captured_at, text_hash, text, domain_created from {t('site_snapshots')} "
            "order by domain, captured_at desc"))}
    due = datetime.now().astimezone() - timedelta(hours=settings.SITES_EVERY_HOURS)
    todo = [d for d in domains(db) if force or d not in last or last[d][0] < due][:limit]
    out = {"checked": 0, "changed": 0, "errors": 0, "alerts": 0}
    new_alerts = []
    for d in todo:
        page = fetch(d)
        prev = last.get(d)
        age = {"domain_created": prev[3]} if prev and prev[3] else domain_age(d)
        h = hashlib.sha256(page["text"].encode()).hexdigest() if page.get("text") else None
        changed = bool(prev and h and prev[1] and h != prev[1])
        row = {"domain": d, "url": page.get("url"), "http_status": page.get("http_status"), "title": page.get("title"),
               "text_hash": h, "text": page.get("text"), "changed": changed,
               "diff_summary": diff_summary(prev[2] or "", page["text"]) if changed else None,
               "domain_created": age.get("domain_created"), "registrar": age.get("registrar"), "error": page.get("error")}
        with eng.begin() as c:
            c.execute(text(f"insert into {t('site_snapshots')} (domain, url, http_status, title, text_hash, text, changed, diff_summary, "
                           "domain_created, registrar, error) values (:domain, :url, :http_status, :title, :text_hash, :text, :changed, "
                           ":diff_summary, :domain_created, :registrar, :error)"), row)
        out["checked"] += 1
        out["errors"] += bool(page.get("error"))
        if changed:
            out["changed"] += 1
            new_alerts.append({"key": f"site:{d}:{h[:16]}", "type": "site_changed", "severity": "info", "title": f"Изменился сайт {d}",
                               "body": row["diff_summary"], "target_type": None, "target_id": None, "evidence": [{"url": row["url"]}]})
        created = age.get("domain_created")
        if created and (date.today() - created).days < 180:
            new_alerts.append({"key": f"young:{d}", "type": "young_domain", "severity": "high", "title": f"Молодой домен {d}",
                               "body": f"Зарегистрирован {created:%d.%m.%Y} — {(date.today() - created).days} дн. назад (R10: моложе 180 дней).",
                               "target_type": None, "target_id": None, "evidence": [{"url": row["url"] or f'https://{d}/'}]})
    mirror.outbox_add(new_alerts)  # сначала локально: обрыв связи уведомление не теряет
    out["alerts"] = alerts.flush()
    return out
