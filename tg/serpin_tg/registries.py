"""Официальные списки для проверки легальности: программа сама берёт их с сайтов ведомств.

  АФМ   — «Реестр юридических лиц и проектов… с признаками финансовой пирамиды» и реестр организаций по уголовным делам (gov.kz);
          таблица осуждённых людей на той же странице НЕ берётся: сверять участников чатов по имени нельзя — однофамильцы;
  МФЦА  — действующие лицензии публичного реестра AFSA;
  АРРФР — списки лежат файлами в /uploads/, а robots.txt gov.kz закрывает этот раздел для программ. Файл скачивает сотрудник
          и кладёт в папку reestry — дальше программа сама; за датой обновления на странице она следит.
"""
import csv
import html as _html
import os
import re
import shutil
import subprocess
import time
import urllib.error
from datetime import date
from pathlib import Path

from serpin_tg import osint, sites

GOV = "https://www.gov.kz"
AFM_PAGE = GOV + "/org/afm/activities/48274?lang=ru"
# известные страницы реестров: раздел АФМ иногда открывается без списка документов
AFM_KNOWN = ((GOV + "/org/afm/documents/details/997176?lang=ru", "Реестр юридических лиц и проектов, связанных с противоправной деятельностью с признаками финансовой пирамиды"),
             (GOV + "/org/afm/press/article/details/243436?lang=ru", "Реестр сведений о юридических лицах по уголовным правонарушениям в сфере экономической деятельности"),
             (GOV + "/org/afm/press/article/details/225297?lang=ru", "Реестр сведений о юридических лицах по уголовным правонарушениям в сфере экономической деятельности"))
AFSA = "https://publicreg.myafsa.com"
AFSA_LISTS = (("authorised", "лицензированные компании"), ("authorised_mi", "рыночные институты"), ("dasp", "цифровые активы"), ("fintech", "FinTech Lab"))
MAX_LIST_PAGES = 40
ARRFR_FILES = (("ARRFR:warning", "Организации с признаками недобросовестной деятельности (PDF)", GOV + "/org/ardfm/documents/details/318075?lang=ru"),
               ("ARRFR:licensed", "Реестр лицензий микрофинансовых организаций (Excel)", GOV + "/org/ardfm/documents/details/282950?lang=ru"))

# тот же список — FORMS в web/js/registry.js
FORMS = ("микрофинансовая организация|товарищество с ограниченной ответственностью|акционерное общество|общество с ограниченной ответственностью|жауапкершілігі шектеулі серіктестік|"
         "тоо|ао|ооо|оао|зао|пао|ип|кх|пк|мфо|тов|жшс|ақ|llp|llc|ltd|limited|jsc|inc|corp|co|gmbh|plc")
_FORMS = re.compile(rf"(?:^| )(?:{FORMS})(?= |$)")


_LOOK = str.maketrans("авеёкмнорстухі", "abeekmhopctyxi")  # русские буквы, неотличимые от латинских


def norm_name(s: str | None) -> str:
    """«ТОО «Ромашка-Инвест»» → «ромашка инвест». Слово, где латиница смешана с кириллицей («Сapital» с русской «С»), читается как латинское."""
    s = re.sub(r"\w+", lambda m: m.group(0).translate(_LOOK) if re.search(r"[a-z]", m.group(0)) and re.search(r"[а-яёі]", m.group(0)) else m.group(0), (s or "").lower())
    t = " " + re.sub(r"[^0-9a-zа-яәғқңөұүһі]+", " ", (s or "").lower().replace("ё", "е")) + " "
    return re.sub(r"\s+", " ", _FORMS.sub(" ", _FORMS.sub(" ", t))).strip()


def bins(s: str | None) -> list[str | None]:
    """Числа из ячейки «БИН» по порядку; опечатка источника (не 12 цифр) — None, а не обрезанный чужой номер."""
    return [x if len(x) == 12 else None for x in re.findall(r"\d{9,}", s or "")]


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def tables(page: str) -> list[list[list[str]]]:
    return [[[_text(c) for c in re.findall(r"<t[dh]\b.*?</t[dh]>", r, re.S | re.I)] for r in re.findall(r"<tr\b.*?</tr>", t, re.S | re.I)]
            for t in re.findall(r"<table\b.*?</table>", page, re.S | re.I)]


def _quoted(s: str) -> list[str]:
    s = re.split(r"[–—-]?\s*не связан", s)[0]  # «X – не связан с косметическим продуктом «X»»
    found = re.findall(r"«([^«»]+)(?:»|$)|[\"“]([^\"“”]+)[\"”]", s)
    return [x for a, b in found if norm_name(x := (a or b).strip())]


def parse_afm(page: str) -> list[dict]:
    """Строки таблиц, где есть столбец с названием организации или проекта. Таблица людей пропускается."""
    out, seen = [], set()
    for t in tables(page):
        head = [h.lower() for h in (t[0] if t else [])]
        name_i = next((i for i, h in enumerate(head) if re.search(r"назван|наименован", h)), None)
        if name_i is None or any("фамил" in h or "рожден" in h for h in head):
            continue
        col = {k: next((i for i, h in enumerate(head) if re.search(rx, h)), None) for k, rx in (("bin", r"\bбин\b"), ("art", r"стат|ст\s*\."), ("res", r"решен"))}
        for r in t[1:]:
            cell = lambda k: r[col[k]] if col[k] is not None and col[k] < len(r) else ""  # noqa: B023, E731
            if len(r) <= name_i or (cell("art") and "217" not in cell("art")):  # 217 УК РК — финансовая пирамида; другие статьи сюда не относятся
                continue
            full, nums = r[name_i], bins(cell("bin"))
            names = _quoted(full) or [full]
            rows = list(zip(names, nums)) if len(names) == len(nums) else [(n, nums[0] if i == 0 and nums else None) for i, n in enumerate(names)] + [(full, b) for b in nums[1:]]
            rows += [(n, None) for n in _quoted(cell("bin"))]
            what = "ст. 217 УК РК" + (f", {cell('res')}" if cell("res") else "")
            for n, b in rows:
                k = (norm_name(n), b)
                if k[0] and k not in seen:
                    seen.add(k)
                    out.append({"name": n[:500], "name_norm": k[0], "bin": b, "license": None, "activity": what, "domain": None})
    return out


def afm_links(page: str) -> list[tuple[str, str]]:
    """Страницы реестров в разделе АФМ «Финансовые пирамиды»: новый реестр подхватится сам."""
    out = {}
    for href, inner in re.findall(r'<a\b[^>]*href="(/[^"?]*/(?:documents|press/article)/details/\d+)[^"]*"[^>]*>(.*?)</a>', page, re.S | re.I):
        m = re.search(r"Реестр .*", _text(inner))
        if m:
            out.setdefault(href, re.split(r"\s+\d{1,2} \w+ 20\d\d", m.group(0))[0])
    return [(GOV + h + "?lang=ru", t) for h, t in out.items()]


def updated(page: str) -> str | None:
    m = re.search(r"Дата обновления\s*:?\s*(\d{1,2} [а-я]+ 20\d\d)", _text(page), re.I)
    return m.group(1) if m else None


def parse_afsa(page: str) -> list[dict]:
    """Только действующие лицензии: приостановленная или отозванная легальность не подтверждает."""
    out = []
    for t in tables(page):
        if not t or "company name" not in [h.lower() for h in t[0]]:
            continue
        col = {h.lower().strip(": "): i for i, h in enumerate(t[0])}
        for r in t[1:]:
            if len(r) < len(t[0]):
                continue
            status = r[col.get("status of the license", 0)].lower()
            if status == "active":
                n = r[col["company name"]]
                out.append({"name": n, "name_norm": norm_name(n), "bin": None, "license": r[col["license number"]], "activity": r[col.get("ordered activities", 0)][:500], "domain": None})
    return out


def suspended(note: str | None, today: date) -> bool:
    """Приостановлена ли лицензия сейчас. Записи накапливаются: важна самая поздняя дата возобновления; нет даты — приостановлена."""
    if not note or "риостановлен" not in note:
        return False
    back = [date(int(y), int(m), int(d)) for d, m, y in re.findall(r"возобновления[^\d]{0,40}(\d{2})\.(\d{2})\.(\d{4})", note)]
    return not back or max(back) > today


def parse_arrfr(path: Path, today: date | None = None) -> list[dict]:
    """Реестр лицензий на микрофинансовую деятельность (Excel с сайта АРРФР). Не тот файл — ValueError с причиной."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=False, data_only=True)
    rows = [[("" if v is None else str(v)).strip() for v in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
    top = " ".join(x for r in rows[:15] for x in r).lower()
    if "коллекторск" in top:
        raise ValueError("это реестр коллекторских агентств, а не лицензий")
    if "неактуальн" in top:
        raise ValueError("в файле написано, что этот реестр неактуален с 01.01.2021")
    if "лицензи" not in top or "микрофинанс" not in top:
        raise ValueError("это не реестр лицензий на микрофинансовую деятельность")
    h = next((i for i, r in enumerate(rows[:15]) if any(re.search(r"наименован", x, re.I) for x in r) and any(x.upper() == "БИН" for x in r)), None)
    if h is None:
        raise ValueError("не нашлись столбцы «Наименование» и «БИН»")
    col = lambda rx: next((i for i, x in enumerate(rows[h]) if re.search(rx, x, re.I)), None)  # noqa: E731
    name, bin_, lic, stop, kind = col("наименован"), col(r"^бин$"), col(r"^лицензия"), col("приостановлен"), col(r"^вид ")
    out = []
    for r in rows[h + 1:]:
        b = bins(r[bin_])
        if not r[name] or not b:
            continue
        what = (r[kind] if kind is not None and r[kind] else "микрофинансовая деятельность")
        out.append({"name": r[name][:500], "name_norm": norm_name(r[name]), "bin": b[0], "license": (r[lic] or None) if lic is not None else None, "domain": None,
                    "activity": what + ("; действие лицензии приостановлено" if stop is not None and suspended(r[stop], today or date.today()) else "")})
    if not out:
        raise ValueError("в файле нет строк с организациями")
    return out


# ── Список недобросовестных организаций АРРФР (PDF) ──────────────────────────
NO_SITE = re.compile(r"сайтты[ңн]\s+болуы\s+туралы\s+ақпарат\s+жоқ\s*/?|нет\s+информации\s+о\s+наличии\s+сайта", re.I)
WHAT = re.compile(r"^(?:(?:брокерская|трейдерская|производственная)\s+компания|компания|интернет[- ]проект|онлайн\s+инвестицонный\s+проект|проект|платформа|торговая\s+платформа|корпоративный\s+фонд|"
                  r"фонд|потребительский\s+кооператив)(?![\w-])\s*[-–]?\s*", re.I)
NOT_THEIRS = re.compile(r"(^|\.)(fca\.org\.uk|finstore\.by)$")  # в столбце «сайт» попадаются сайты регуляторов и посторонних площадок


def pdf_text(path: Path) -> str:
    """Текст PDF с сохранением столбцов: pdftotext из Git для Windows (режим -table есть только в нём)."""
    roots = [os.environ.get(x) for x in ("ProgramFiles", "ProgramFiles(x86)")] + [str(Path(os.environ.get("LOCALAPPDATA") or ".") / "Programs")]
    git = [Path(r) / "Git" / "mingw64" / "bin" / "pdftotext.exe" for r in roots if r]
    for exe in [*(str(p) for p in git if p.is_file()), shutil.which("pdftotext")]:
        if exe:
            r = subprocess.run([exe, "-table", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=60)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.decode("utf-8", "replace")
    raise ValueError("чтобы прочитать PDF, нужен Git для Windows (git-scm.com)")


def warning_rows(text: str) -> list[tuple[str, str]]:
    """(наименование, сайты) из текста таблицы. Номера строк идут подряд — по ним видно, что ничего не потеряно."""
    out: list[list[str]] = []
    for line in text.replace("\f", "\n").splitlines():
        if re.match(r"\s*(?:\*|Ескерту)", line) and out:
            break
        m = re.match(r"\s*(\d{1,4})\s+(\S.*)", line)
        if m and int(m.group(1)) == len(out) + 1:
            out.append(["", ""])
            line = m.group(2)
        elif not out or not line.strip():
            continue
        line = NO_SITE.sub("   ", line)
        cut = re.search(r"\s{3,}|\s+(?=(?:h\w*tps?\s*:|www\.))", line.rstrip())
        a, b = (line[:cut.start()], line[cut.end():]) if cut else (line, "")
        if cut and not a.strip() and not re.search(r"\.\w{2,}|://", b):
            a, b = b, ""
        out[-1][0] = re.sub(r"\s+", " ", f"{out[-1][0]} {a}").strip()
        out[-1][1] = re.sub(r"\s+", " ", f"{out[-1][1]} {b}").strip()
    return [(a, b) for a, b in out]


def warning_names(full: str) -> list[str]:
    """Все названия строки: «Secvision Limited» (Trading Teck) → два; формы и слова «компания», «проект» отброшены."""
    s = WHAT.sub("", re.sub(r"\(\s*см\..*?\)", "", full).strip()).strip(" .")
    parts = _quoted(s.replace("“", '"').replace("”", '"'))
    rest = re.sub(r"[«\"][^»\"]*[»\"]?", "|", s)
    parts += re.split(r"[|()]|\s+и\s+", rest)
    out = []
    for p in (q for x in parts for q in x.split(", ")):
        p = WHAT.sub("", p.strip(" .,»«")).strip(" .,»«")
        n = norm_name(p)
        if len(n.replace(" ", "")) >= 3 and n not in map(norm_name, out) and n not in ("deluxe hotel spa", "ltd"):
            out.append(p)
    return out


def warning_sites(cell: str) -> list[str]:
    s = re.sub(r"(h\w*tps?)\s*:\s*//\s*", "http://", cell)
    hosts = [sites.host_of(x.strip(" .;,")) for x in re.split(r"[\s;,]+", s) if "." in x]
    return list(dict.fromkeys(re.sub(r"^ww\d*\.", "", h) for h in hosts if h and re.search(r"\.[a-zа-я]{2,}$", h) and not NOT_THEIRS.search(h)))


def parse_warning(path: Path) -> list[dict]:
    """PDF АРРФР → записи списка. Рядом сохраняется таблица .csv: её программа читает и там, где PDF прочитать нечем."""
    table = path.with_suffix(".csv")
    if path.suffix.lower() == ".pdf" and not (table.is_file() and table.stat().st_mtime >= path.stat().st_mtime):
        text = pdf_text(path)
        if not re.search(r"привлечени\w+\s+денег|недобросовестн", text):
            raise ValueError("это не список организаций с признаками недобросовестной деятельности")
        rows = warning_rows(text)
        if len(rows) < 50:
            raise ValueError(f"в PDF удалось прочитать только {len(rows)} строк: вид таблицы изменился")
        with table.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f, delimiter=";").writerows([("№", "Наименование", "Сайт"), *((i, *r) for i, r in enumerate(rows, 1))])
    with table.open(encoding="utf-8-sig", newline="") as f:
        data = list(csv.reader(f, delimiter=";"))
    if not data or data[0][:3] != ["№", "Наименование", "Сайт"]:
        raise ValueError("это не таблица списка АРРФР")
    out, seen = [], set()
    for n, full, cell in (r[:3] for r in data[1:] if len(r) >= 3):
        names, hosts = warning_names(full), warning_sites(cell)
        for i in range(max(len(names), len(hosts))):
            name, host = names[i] if i < len(names) else (names or [full])[0], hosts[i] if i < len(hosts) else None
            if (k := (norm_name(name), host)) not in seen:
                seen.add(k)
                out.append({"name": name[:500], "name_norm": k[0], "bin": None, "license": None, "domain": host, "activity": f"признаки недобросовестной деятельности, № {n} в списке АРРФР"})
    return out


# лицензия ломбарда или микрофинансовой организации — не разрешение принимать вложения: риск она не снижает (R4, а не R5)
MICRO = re.compile(r"микрофинанс|ломбард|кредитное товарищ", re.I)


class Site(osint.Reader):
    """Тот же вежливый читатель (robots.txt, паузы, никакого обхода защиты), но отдаёт разметку: нужны таблицы."""

    def page(self, url: str, tries: int = 3) -> str:
        for n in range(1, tries + 1):
            try:
                if not self.allowed(url):
                    raise osint.CantRead("сайт запрещает сбор программами (robots.txt)")
                _, _, body = self._open(url)
                break
            except osint.CantRead:
                raise
            except urllib.error.HTTPError as e:  # отказ — не настаиваем
                raise osint.CantRead(f"сайт ответил {e.code}") from None
            except Exception as e:  # noqa: BLE001 — gov.kz временами обрывает ответ: пробуем ещё
                if n == tries:
                    raise osint.CantRead(f"сайт не ответил ({type(e).__name__})") from None
                time.sleep(3 * n)
        if osint.CHALLENGE.search(body[:20000]):
            raise osint.CantRead("сайт проверяет, не робот ли это")
        return body


def load_afm(site: Site) -> list[dict]:
    try:
        fresh = afm_links(site.page(AFM_PAGE))  # новый реестр подхватится сам
    except osint.CantRead:
        fresh = []
    links = list({**dict(fresh), **dict(AFM_KNOWN)}.items())
    out, seen, bad = [], set(), None
    for url, title in links:
        try:
            p = site.page(url)
        except osint.CantRead as e:
            bad = e
            continue
        label = f"АФМ: {title[:90]}{'…' if len(title) > 90 else ''}" + (f" ({d})" if (d := updated(p)) else "")
        for r in parse_afm(p):
            k = (r["name_norm"], r["bin"])
            if k not in seen:
                seen.add(k)
                out.append({**r, "registry": "AFM", "list_kind": "warning", "url": url, "source_file": label})
    if bad:  # неполный список выглядел бы как «организации в реестре нет»
        raise osint.CantRead(f"одна из страниц реестра не открылась: {bad}")
    if not out:
        raise osint.CantRead("в реестре АФМ не нашлось таблицы с организациями: страница изменилась")
    return out


def load_afsa(site: Site) -> list[dict]:
    out, seen = [], set()
    site.lang = "en"  # заголовки таблиц — на языке запроса
    for path, title in AFSA_LISTS:
        last, n = 1, 1
        while n <= min(last, MAX_LIST_PAGES):
            url = f"{AFSA}/{path}/" + (f"?page={n}" if n > 1 else "")
            p = site.page(url)
            last = max([last, *map(int, re.findall(r"[?&]page=(\d+)", p))])
            for r in parse_afsa(p):
                if r["license"] not in seen:
                    seen.add(r["license"])
                    out.append({**r, "registry": "AIFC", "list_kind": "licensed", "url": f"{AFSA}/{path}/", "source_file": f"МФЦА: {title}, действующие лицензии"})
            n += 1
    if not out:
        raise osint.CantRead("в реестре МФЦА не нашлось таблицы с лицензиями: страница изменилась")
    return out


AUTO = (("AFM:warning", "АФМ: реестры финансовых пирамид", AFM_PAGE, load_afm), ("AIFC:licensed", "МФЦА: действующие лицензии", AFSA, load_afsa))


# ── Сверка ───────────────────────────────────────────────────────────────────
def index(entries: list[dict]) -> dict:
    ix = {"bin": {}, "domain": {}, "name": {}, "loaded": set()}
    for r in entries:
        for k, v in (("bin", r.get("bin")), ("domain", r.get("domain")), ("name", r.get("name_norm") or norm_name(r["name"]))):
            if v:
                ix[k].setdefault(v, []).append(r)
        ix["loaded"].add((r["registry"], r["list_kind"]))
    return ix


def compare(subject: dict, ix: dict) -> list[dict]:
    """Результаты для досье. subject: {names, bins, domains}.

    В списке предупреждений — по БИН, сайту или точному названию (проекты в реестре АФМ записаны только названием).
    Лицензия по одному названию НЕ записывается: чужим именем прикрываются, а лицензия снижает риск — это решает сотрудник."""
    names = {norm_name(n): n for n in subject["names"] if len(norm_name(n)) >= 3}
    hits: dict[tuple, list] = {}
    for how, keys in (("bin", subject["bins"]), ("domain", subject["domains"]), ("name", [n for n in names if len(n) >= 5])):
        for k in keys:
            near = [k] if how != "domain" else [k.split(".", i)[-1] for i in range(k.count("."))]  # my.site.kz → и site.kz
            for r in (r for x in near for r in ix[how].get(x, [])):
                word = {"bin": f"БИН {k}", "domain": f"сайт {k}", "name": f"название «{names.get(k)}»"}[how]
                hits.setdefault((r["registry"], r["list_kind"]), []).append((how, word, r))
    out = []
    asked = ", ".join([*names.values(), *subject["bins"], *subject["domains"]][:8])
    if not (names or subject["bins"] or subject["domains"]):
        return out
    for reg, kind in sorted(ix["loaded"]):
        h = hits.get((reg, kind), [])
        sure = [x for x in h if x[0] != "name"]
        if kind == "warning" and h:
            r = h[0][2]
            out.append({"key": f"{reg}:warning:" + ",".join(sorted({x[2]["name_norm"] for x in h})), "registry": reg, "status": "warning", "subject": r["name"], "license": None, "sure": bool(sure),
                        "source_url": r.get("url"), "details": f"Автосверка: совпало {', '.join(sorted({x[1] for x in h}))}. В списке: «{r['name']}»" + (f" — {r['activity']}" if r.get("activity") else "")
                        + f" ({r.get('source_file') or 'загруженный список'})" + ("" if sure else ". Совпало только название — проверьте, что это та же организация")})
        elif kind == "licensed" and sure:
            r = sure[0][2]
            micro = bool(MICRO.search(r.get("activity") or ""))
            out.append({"key": f"{reg}:licensed:{r['name_norm']}", "registry": reg, "status": "activity_mismatch" if micro else "found_licensed", "subject": r["name"], "license": r.get("license"), "sure": True, "source_url": r.get("url"),
                        "details": f"Автосверка: совпало {sure[0][1]}. Вид деятельности: {r.get('activity') or 'не указан'}" + (". Приём вложений от граждан эта лицензия не подтверждает — проверьте" if micro else "")})
        elif kind == "licensed" and not h:
            out.append({"key": f"{reg}:licensed:none", "registry": reg, "status": "not_found", "subject": next(iter(names.values()), None) or asked, "license": None, "sure": True,
                        "source_url": next((r.get("url") for r in _of(ix, reg, kind)), None), "details": f"Автосверка: {'в реестре микрофинансовых лицензий' if reg == 'ARRFR' else 'среди действующих лицензий'} совпадений нет (искали: {asked})"})
    return out


def _of(ix: dict, reg: str, kind: str):
    return (r for rows in ix["name"].values() for r in rows if r["registry"] == reg and r["list_kind"] == kind)
