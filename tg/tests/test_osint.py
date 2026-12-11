"""Сведения из интернета: совпадение компании, чтение страниц и запасной путь, отзывы, сбор на локальном сайте. Без сети."""
import base64
import json
import urllib.error
from datetime import date

import pytest

from serpin_tg import localsite, osint
from serpin_tg.db import session_scope
from serpin_tg.models import Message
from serpin_tg.settings import settings
from test_localsite import api  # noqa: F401

P = {"id": 1, "name": "ТОО «Алтын Капитал»", "legal_name": "Altyn Group", "domain": "https://www.altyn.example/ru", "bin": "123456789012", "fields": {"офис": "+7 (700) 000-11-22"}}


def test_company_and_match():
    c = osint.company(P)
    assert c["names"] == ["Алтын Капитал", "Altyn Group"] and c["domain"] == "altyn.example" and c["phones"] == {"7000001122"}
    assert osint.match(c, "звоните 8 700 000 11 22") == "exact" and osint.match(c, "сайт altyn.example") == "exact"
    assert osint.match(c, "сайт notaltyn.example") is None
    assert osint.match(c, "Алтын капитал: отзывы вкладчиков") == "likely" and osint.match(c, "кафе алтын капитал, вкусный плов") == "name"
    assert osint.match(c, "Алтын капиталист") is None
    q = osint.queries(c)
    assert '"Алтын Капитал" site:2gis.kz' in q and '"123456789012"' in q and not any("700" in x for x in q)  # телефон наружу не уходит


def test_kinds_and_urls():
    c = osint.company(P)
    assert osint.kind_of("https://2gis.kz/almaty/firm/1", "", c) == ("review", "2ГИС")
    assert osint.kind_of("https://m.vk.com/x", "", c) == ("social", "VK")
    assert osint.kind_of("https://www.gov.kz/memleket/1", "", c)[0] == "official" and osint.kind_of("https://x.example/1", "Отзывы о компании", c)[0] == "review"
    assert osint.finding_key("http://www.a.example/p/?utm_source=1#x") == osint.finding_key("https://a.example/p")


def test_search_xml():
    xml = """<yandexsearch><response><results><grouping><group><doc><url>https://a.example/1</url><title>Отзывы <hlword>Алтын</hlword></title>
      <modtime>20261201T000000</modtime><passages><passage>это <hlword>пирамида</hlword></passage><passage>не выводят деньги</passage></passages></doc></group></grouping></results></response></yandexsearch>"""
    assert osint.parse_search(xml.encode()) == [{"url": "https://a.example/1", "title": "Отзывы Алтын", "snippet": "это пирамида … не выводят деньги", "date": "2026-12-01"}]
    assert osint.parse_search(b'<yandexsearch><response><error code="15">none</error></response></yandexsearch>') == []
    with pytest.raises(osint.SearchOff):
        osint.parse_search(b'<yandexsearch><response><error code="32">limit</error></response></yandexsearch>')


def test_search_request(monkeypatch):
    monkeypatch.setattr(settings, "YANDEX_SEARCH_KEY", "secret")
    monkeypatch.setattr(settings, "YANDEX_FOLDER_ID", "f1")
    seen = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return json.dumps({"rawData": base64.b64encode(b"<yandexsearch><response/></yandexsearch>").decode()}).encode()

    def opened(req, timeout):
        seen.update(json.loads(req.data), auth=req.get_header("Authorization"))
        return R()
    monkeypatch.setattr(osint.urllib.request, "urlopen", opened)
    assert osint.search("запрос") == [] and seen["folderId"] == "f1" and seen["auth"] == "Api-Key secret" and seen["query"]["queryText"] == "запрос"

    def refused(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)
    monkeypatch.setattr(osint.urllib.request, "urlopen", refused)
    with pytest.raises(osint.SearchOff) as e:
        osint.search("запрос")
    assert "secret" not in str(e.value) and "YANDEX_SEARCH_KEY" in str(e.value)


# ── чтение страниц ──
def reader(monkeypatch, pages):
    """pages: адрес → HTML или код ответа."""
    monkeypatch.setattr(osint.sites, "_public", lambda h: True)
    r, asked = osint.Reader(pause=0), []

    def opened(url, kind="text/html"):
        osint.check(url)
        asked.append(url)
        v = pages.get(url, 404)
        if isinstance(v, int):
            raise urllib.error.HTTPError(url, v, "x", {}, None)
        return 200, url, v
    monkeypatch.setattr(r, "_open", opened)
    return r, asked


def test_reader_respects_refusals(monkeypatch):
    r, asked = reader(monkeypatch, {"https://a.example/robots.txt": "User-agent: *\nDisallow: /closed", "https://a.example/open": "<title>T</title><p>текст</p>",
                                    "https://b.example/robots.txt": 403, "https://c.example/1": "<script src='https://servicepipe.tech/x.js'></script>", "https://d.example/1": 403})
    assert r.read("https://a.example/open")["title"] == "T"
    for url in ("https://a.example/closed", "https://b.example/1", "https://c.example/1", "https://d.example/1", "https://2gis.kz/firm/1", "https://www.instagram.com/x", "file:///c:/x"):
        with pytest.raises(osint.CantRead):
            r.read(url)
    assert "https://b.example/1" not in asked and not any("2gis" in u or "instagram" in u for u in asked)
    n = len(asked)
    with pytest.raises(osint.CantRead):  # отказал один раз — больше не спрашиваем
        r.read("https://c.example/2")
    assert len(asked) == n


def test_private_addresses_closed(monkeypatch):
    for u in ("http://127.0.0.1:5180/", "http://localhost/"):
        with pytest.raises(osint.CantRead):
            osint.check(u)
    with pytest.raises(osint.CantRead):  # и по перенаправлению
        osint._Redirects().redirect_request(None, None, 302, "", {}, "http://127.0.0.1/")


def quiet_site(monkeypatch):
    monkeypatch.setattr(osint.sites, "domain_age", lambda d: {"domain_created": date(2026, 11, 1)})
    monkeypatch.setattr(osint, "first_archived", lambda d: "2026-11-05")


def test_collect_page_and_fallback(monkeypatch):
    quiet_site(monkeypatch)
    r, _ = reader(monkeypatch, {
        "https://altyn.example/": '<title>Алтын</title><p>БИН 123456789012, +7 700 000 11 22</p><a href="https://www.instagram.com/altyn/">i</a><a href="/contacts">к</a>',
        "https://altyn.example/contacts": "<p>info@altyn.example</p>",
        "https://rev.example/1": "<p>Компания Алтын Капитал, отзывы вкладчиков</p><p>Полгода не выводят деньги, считаю это обманом.</p><p>Посторонний текст про погоду и природу</p>",
        "https://deny.example/1": 403})
    hits = [{"url": "https://rev.example/1", "title": "Алтын Капитал", "snippet": "отзывы", "date": None},
            {"url": "https://2gis.kz/firm/7?utm_source=x", "title": "Алтын Капитал — 2ГИС", "snippet": "Отзыв о компании Алтын Капитал: похоже на пирамиду", "date": None},
            {"url": "https://deny.example/1", "title": "Форум", "snippet": "Алтын Капитал инвестиции", "date": None},
            {"url": "https://else.example/1", "title": "Другое", "snippet": "рецепт плова", "date": None}]
    res = osint.collect(P, reader=r, find=lambda q: hits)
    f = {osint.host_of(x["url"]): x for x in res["findings"]}
    assert f["rev.example"]["via"] == "page" and f["rev.example"]["worries"] == ["обман", "не выводят деньги"] and not any("погоду" in x for x in f["rev.example"]["excerpts"])
    assert f["2gis.kz"]["via"] == "search" and f["2gis.kz"]["worries"] == ["пирамида"] and f["2gis.kz"]["url"] == "https://2gis.kz/firm/7"
    assert f["deny.example"]["via"] == "search" and f["deny.example"]["note"] and "else.example" not in f
    assert f["instagram.com"]["match"] == "exact" and "моложе 180" in " ".join(f["altyn.example"]["excerpts"])
    assert "info@altyn.example" in " ".join(f["altyn.example"]["excerpts"])
    assert (res["search"], res["pages"], res["snippets"]) == ("ok", 1, 2)


def test_one_path_works_without_other(monkeypatch):
    quiet_site(monkeypatch)
    r, _ = reader(monkeypatch, {"https://altyn.example/": "<title>Алтын</title>"})

    def broken(q):
        raise osint.SearchOff("Яндекс: лимит")
    res = osint.collect(P, reader=r, find=broken)
    assert res["search"] == "error" and [x["kind"] for x in res["findings"]] == ["site"]
    r, _ = reader(monkeypatch, {"https://altyn.example/robots.txt": 403})
    res = osint.collect(P, reader=r, find=lambda q: [{"url": "https://2gis.kz/firm/7", "title": "Алтын Капитал", "snippet": "отзыв", "date": None}])
    assert res["site_note"] and {x["kind"] for x in res["findings"]} == {"site", "review"}


# ── отзывы ──
PASTE = """Алтын Капитал
4.1
15 отзывов
Асель К.
12 отзывов
3 декабря 2026
Вложила деньги, теперь не выводят.
Обещают каждую неделю.
Полезно 4
Ответить
Официальный ответ
5 декабря 2026
Здравствуйте, напишите нам в директ.
Ерлан
1 отзыв, 2 фото
вчера, отредактирован
Всё хорошо
Полезно?
Марат Б
28 желтоқсан
Ақшаны қайтармайды, алаяқтар"""


def test_parse_reviews():
    r = osint.parse_reviews(PASTE, date(2026, 12, 11))
    assert [(x["author"], x["date"]) for x in r] == [("Асель К.", "2026-12-03"), ("Ерлан", "2026-12-10"), ("Марат Б", "2025-12-28")]
    assert r[0]["text"] == "Вложила деньги, теперь не выводят.\nОбещают каждую неделю." and r[1]["text"] == "Всё хорошо"
    assert osint.parse_reviews("Просто текст без дат, но важный") == [{"author": None, "date": None, "text": "Просто текст без дат, но важный"}] and osint.parse_reviews("  ") == []
    assert "мошенничество" in osint.worries(r[2]["text"])


# ── локальный сайт ──
def test_site_flow(api, monkeypatch):  # noqa: F811
    _, [p] = api("POST", "/rest/v1/projects", {"name": "Алтын Капитал"})
    st, [run] = api("POST", "/rest/v1/osint_runs", {"project_id": p["id"]})
    assert st == 201 and run["status"] == "new" and api("POST", "/rest/v1/osint_runs", {"project_id": p["id"]})[0] == 409
    one = {"key": "k1", "kind": "review", "source": "2ГИС", "url": "https://2gis.kz/1", "title": "О", "excerpts": ["пирамида"], "worries": ["пирамида"], "match": "likely", "via": "page", "date": None, "note": None}
    res = {"search": "ok", "search_note": None, "pages": 1, "snippets": 0, "site_note": None, "findings": [one]}
    monkeypatch.setattr(osint, "collect", lambda proj, tell: res)
    assert localsite.osint_tick() == 1
    [f] = api("GET", "/rest/v1/osint_findings?order=id")[1]
    assert api("GET", "/rest/v1/osint_runs")[1][0]["status"] == "done" and any(a["type"] == "osint" for a in api("GET", "/rest/v1/alerts")[1])
    assert api("PATCH", f"/rest/v1/osint_findings?id=eq.{f['id']}", {"verdict": "reject"})[1][0]["verdict"] == "reject"
    assert api("PATCH", f"/rest/v1/osint_findings?id=eq.{f['id']}", {"title": "x"})[0] == 400
    res["findings"] = [{**one, "via": "search", "excerpts": ["короче"]}]  # повторный сбор: решение и прочитанная страница сохраняются
    api("POST", "/rest/v1/osint_runs", {"project_id": p["id"]})
    localsite.osint_tick()
    [f] = api("GET", "/rest/v1/osint_findings")[1]
    assert f["verdict"] == "reject" and f["excerpts"] == ["пирамида"]
    paste = {"project_id": p["id"], "url": "https://2gis.kz/almaty/firm/1/tab/reviews", "text": PASTE}
    assert len(api("POST", "/rest/v1/osint_findings", paste)[1]) == 3 and api("POST", "/rest/v1/osint_findings", paste)[1] == []
    assert api("POST", "/rest/v1/osint_findings", {**paste, "url": "javascript:alert(1)"})[0] == 400
    api("DELETE", f"/rest/v1/projects?id=eq.{p['id']}")
    assert api("GET", "/rest/v1/osint_findings")[1] == [] and api("GET", "/rest/v1/osint_runs")[1] == []


def test_auto_start(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "YANDEX_SEARCH_KEY", "k")
    monkeypatch.setattr(settings, "YANDEX_FOLDER_ID", "f")
    _, [p] = api("POST", "/rest/v1/projects", {"name": "Алтын Капитал"})
    api("POST", "/rest/v1/project_links", {"project_id": p["id"], "target_type": "channel", "target_id": 1})
    assert localsite.osint_due() == []
    with session_scope() as db:
        for m, s in zip(db.query(Message).limit(3), ("S1", "S3", "S6")):
            m.ai_signs = {s: "цитата"}
    assert localsite.osint_due() == [p["id"]]
    monkeypatch.setattr(osint, "collect", lambda *a: {"search": "no_key", "search_note": "нет ключа", "pages": 0, "snippets": 0, "site_note": None, "findings": []})
    assert localsite.osint_tick() == 1 and localsite.osint_due() == [p["id"]]  # ключ появился — собрать с поиском
    monkeypatch.setattr(osint, "collect", lambda *a: {"search": "ok", "search_note": None, "pages": 0, "snippets": 0, "site_note": None, "findings": []})
    assert localsite.osint_tick() == 1 and localsite.osint_due() == []
    api("PATCH", f"/rest/v1/projects?id=eq.{p['id']}", {"status": "not_pyramid"})
    assert localsite.osint_due() == []
