"""Автоматика: разбор официальных списков, проекты из связанных чатов, сверка. Без сети."""
from datetime import datetime

import pytest

from serpin_tg import autopilot, localsite, mirror, osint, registries
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, Identifier, IdentifierOccurrence, Message
from test_localsite import api  # noqa: F401

AFM = """<p>Дата обновления 15 апреля 2026</p><table><tr><th>№</th><th>Название юридического лица</th><th>Статья УК</th><th>БИН</th><th>Принятое решение</th></tr>
<tr><td>1.</td><td>ТОО «Альфа» и ТОО «Бета Плюс»</td><td>217</td><td>200540000001, 210140000002</td><td>приговор</td></tr>
<tr><td>2.</td><td>ТОО «Гамма» – не связан с продуктом «Гамма крем»</td><td>217</td><td>2202240000003</td><td>приговор</td></tr>
<tr><td>3.</td><td>ТОО «Другое дело»</td><td>190</td><td>200540000009</td><td>приговор</td></tr></table>
<table><tr><td>№</td><td>Название проекта</td><td>Статья УК</td><td>Принятое решение</td></tr><tr><td>1</td><td>«Omega Gold»</td><td>217</td><td>в производстве</td></tr></table>
<table><tr><td>№</td><td>Фамилия (осужденного)</td><td>Имя</td><td>Дата рождения</td></tr><tr><td>1</td><td>Иванов</td><td>Иван</td><td>01.01.1980</td></tr></table>"""
AFSA = """<table><tr><th>Company name</th><th>License Number</th><th>Status of the license</th><th>Ordered activities</th></tr>
<tr><td>Delta Ltd.</td><td>L-1</td><td>active</td><td>Advising</td></tr><tr><td>Old Ltd.</td><td>L-2</td><td>withdrawn</td><td>Advising</td></tr></table>"""


def test_parse():
    rows = {r["name_norm"]: r for r in registries.parse_afm(AFM)}
    assert set(rows) == {"альфа", "бета плюс", "гамма", "omega gold"}  # другая статья и люди не берутся
    assert rows["альфа"]["bin"] == "200540000001" and rows["бета плюс"]["bin"] == "210140000002"
    assert rows["гамма"]["bin"] is None  # 13 цифр — опечатка источника, а не чужой БИН
    assert rows["omega gold"]["activity"] == "ст. 217 УК РК, в производстве" and registries.updated(AFM) == "15 апреля 2026"
    assert [r["license"] for r in registries.parse_afsa(AFSA)] == ["L-1"]
    assert registries.afm_links('<a class="x" href="/org/afm/documents/details/5?lang=ru"><b>15 апреля 2026</b> Реестр проектов</a><a href="/org/afm/documents/details/6">Методика</a>') \
        == [("https://www.gov.kz/org/afm/documents/details/5?lang=ru", "Реестр проектов")]


def test_compare():
    ix = registries.index([{**r, "registry": "AFM", "list_kind": "warning"} for r in registries.parse_afm(AFM)] + [{**r, "registry": "AIFC", "list_kind": "licensed"} for r in registries.parse_afsa(AFSA)])
    s = lambda names=(), bins=(), domains=(): {(w["registry"], w["status"]): w for w in registries.compare({"names": list(names), "bins": list(bins), "domains": list(domains)}, ix)}  # noqa: E731
    assert s(bins=["200540000001"])["AFM", "warning"]["sure"]
    w = s(["OMEGA GOLD"])["AFM", "warning"]
    assert not w["sure"] and "проверьте" in w["details"]
    assert ("AFM", "warning") not in s(["Omega Gold Trade"])  # похожее — только подсказкой
    assert s(["ТОО «Дельта»"]).keys() == {("AIFC", "not_found")}
    assert s(["Delta"]) == {}  # лицензия по одному названию сама не засчитывается и «не найдено» не пишется
    assert s() == {}


def chats():
    """1–2: общий кошелёк и упоминание, признаки есть; 3: только общая ссылка с 1; 4: сам по себе, один признак."""
    with session_scope() as db:
        for m in db.query(Message):
            db.delete(m)
        db.get(Channel, 1).title, db.get(Channel, 1).participants_count = "Omega Gold", 500
        db.add_all([Channel(id=i, tg_id=i, title=f"Чат {i}", type="group", participants_count=i) for i in (2, 3, 4)])
        db.flush()
        for i, (cid, signs) in enumerate([(1, {"S1": "a", "S6": "b"}), (1, {"S3": "c"}), (2, {"S9": "d"}), (4, {"S6": "e"})]):
            db.add(Message(channel_id=cid, tg_message_id=100 + i, date=datetime(2026, 12, 1), text=f"текст {i}", ai_signs=signs))
        for k, v, cs in (("wallet", "0xabc", (1, 2)), ("tg_username", "@omega", (1, 2)), ("domain", "go.omega.example", (1, 2)), ("domain", "us06web.zoom.us", (1, 2, 3, 4)), ("wallet", "0xdef", (1, 3))):
            x = Identifier(kind=k, value_normalized=v)
            db.add(x)
            db.flush()
            db.add_all([IdentifierOccurrence(identifier_id=x.id, channel_id=c) for c in cs])


def test_projects(api):  # noqa: F811
    mirror.put(autopilot.SEEN, [])
    chats()
    assert len(autopilot.projects_tick()) == 1 and autopilot.projects_tick() == []
    [p] = api("GET", "/rest/v1/projects")[1]
    assert p["name"] == "Omega Gold" and p["domain"] == "omega.example" and p["created_by"] == "автоматически"
    links = api("GET", "/rest/v1/project_links")[1]
    assert {x["target_id"] for x in links} == {1, 2} and "0xabc" in links[0]["note"]
    # сотрудник убрал чат — не возвращается
    api("DELETE", f"/rest/v1/project_links?id=eq.{next(x['id'] for x in links if x['target_id'] == 2)}")
    assert autopilot.projects_tick() == []
    # второе подтверждение связи — чат добавляется сам
    with session_scope() as db:
        x = Identifier(kind="phone", value_normalized="+7 700 000 00 01")
        db.add(x)
        db.flush()
        db.add_all([IdentifierOccurrence(identifier_id=x.id, channel_id=c) for c in (1, 3)])
    assert len(autopilot.projects_tick()) == 1
    assert {x["target_id"] for x in api("GET", "/rest/v1/project_links")[1]} == {1, 3}
    # удалённое досье не создаётся снова
    api("DELETE", f"/rest/v1/projects?id=eq.{p['id']}")
    assert autopilot.projects_tick() == [] and api("GET", "/rest/v1/projects")[1] == []


class Site:
    def __init__(self, broken=False):
        self.broken = broken

    def page(self, url):
        if self.broken:
            raise osint.CantRead("сайт не ответил")
        return AFM if "afm" in url else AFSA if "afsa" in url else "Дата обновления 22 июля 2026"


def test_lists_and_checks(api):  # noqa: F811
    mirror.put(autopilot.SEEN, [])
    mirror.put(autopilot.SOURCES, {})
    chats()
    autopilot.projects_tick()
    assert autopilot.checks_tick() == []  # списков ещё нет
    assert len(autopilot.lists_tick(Site())) == 2 and autopilot.lists_tick(Site()) == []
    n = len(api("GET", "/rest/v1/registry_entries")[1])
    autopilot.refresh()
    autopilot.lists_tick(Site(broken=True))  # сайт не ответил — прежний список остаётся
    assert len(api("GET", "/rest/v1/registry_entries")[1]) == n == 5
    src = {s["key"]: s for s in api("GET", "/rest/v1/registry_sources?select=*")[1]}
    assert src["AFM:warning"]["error"] and src["AFM:warning"]["rows"] == 4 and src["ARRFR:warning"]["site_updated"] == "22 июля 2026"

    assert autopilot.checks_tick() and autopilot.checks_tick() == []
    rows = [r for r in api("GET", "/rest/v1/registry_checks")[1] if r["target_type"] == "project"]
    assert {(r["registry"], r["status"]) for r in rows} == {("AFM", "warning"), ("AIFC", "not_found")}
    [a] = [a for a in api("GET", "/rest/v1/alerts")[1] if a["type"] == "registry_warning"]
    assert a["severity"] == "high" and a["target_type"] == "project"  # только название — не «срочно»
    # отклонённое сотрудником не появляется снова
    bad = next(r for r in rows if r["registry"] == "AFM")
    r = api("PATCH", f"/rest/v1/registry_checks?id=eq.{bad['id']}", {"status": "unknown", "details": "Отклонено сотрудником"})[1][0]
    assert r["checked_by"] == localsite.EMAIL and autopilot.checks_tick() == []
    # название исправили — автоматический вывод по старому названию убирается
    ch = next(r for r in api("GET", "/rest/v1/registry_checks")[1] if r["target_type"] == "channel" and r["status"] == "warning")
    with session_scope() as db:
        db.get(Channel, 1).title = "Другое имя"
    autopilot.checks_tick()
    assert not any(r["id"] == ch["id"] for r in api("GET", "/rest/v1/registry_checks")[1])


@pytest.mark.parametrize("kind,value,ok", [("domain", "us06web.zoom.us", False), ("url", "https://us06web.zoom.us/j/1?pwd=2", True), ("url", "https://youtu.be/abcdef", False), ("domain", "a.example", True), ("company_name", "x", False)])
def test_evidence(kind, value, ok):
    assert bool(autopilot.evidence(kind, value)) is ok


def test_arrfr_file(api, tmp_path, monkeypatch):  # noqa: F811
    import os
    from datetime import date

    import openpyxl

    def book(name, title, age):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append([title])
        ws.append(["№ п/п", " Наименование организации", "БИН", "Лицензия", "", "Приостановление действия лицензии", "Вид микрофинансовой деятельности"])
        ws.append(["", "", "", "Номер", "Дата выдачи"])
        ws.append([1, 'ТОО "Микрофинансовая организация "Альфа"', "200540000001", "Л-1", "", "Приостановлено на 2 месяца. Дата возобновления лицензии 19.01.2027г.\nПриостановлено. Дата возобновления лицензии 21.10.2026г.", "Микрофинансовая организация"])
        ws.append([2, 'ТОО "Бета Ломбард"', "210140000002", "Л-2", "", "Приостановлено. Дата возобновления лицензии 28.03.2024г.", "Ломбардная деятельность"])
        wb.save(tmp_path / name)
        os.utime(tmp_path / name, (age, age))
    book("new.xlsx", "Общий реестр коллекторских агентств", 2_000_000)
    book("right.xlsx", "Реестр лицензий на осуществление микрофинансовой деятельности", 1_000_000)
    a, b = registries.parse_arrfr(tmp_path / "right.xlsx", date(2026, 12, 11))
    assert a["name_norm"] == "альфа" and "приостановлено" in a["activity"] and "приостановлено" not in b["activity"]
    assert "приостановлено" not in registries.parse_arrfr(tmp_path / "right.xlsx", date(2027, 2, 1))[0]["activity"]
    with pytest.raises(ValueError, match="коллекторских"):
        registries.parse_arrfr(tmp_path / "new.xlsx")

    mirror.put(autopilot.SOURCES, {})
    monkeypatch.setattr(autopilot, "FOLDER", tmp_path)
    assert len(autopilot.files_tick()) == 1 and autopilot.files_tick() == []
    rows = api("GET", "/rest/v1/registry_entries")[1]
    assert [r["license"] for r in rows] == ["Л-1", "Л-2"]
    src = next(s for s in autopilot.sources() if s["key"] == "ARRFR:licensed")
    assert src["file"] == "right.xlsx" and "new.xlsx" in src["file_error"]
    # лицензия ломбарда не подтверждает право принимать вложения: риск не снижается
    [w] = registries.compare({"names": ["X"], "bins": ["210140000002"], "domains": []}, registries.index(rows))
    assert w["status"] == "activity_mismatch"


def test_arrfr_warning(api, tmp_path, monkeypatch):  # noqa: F811
    text = """   Список лиц, имеющих признаки деятельности по привлечению денег от граждан
1    «Secvision Limited» (Trading Teck)        https://www.tradingteck.com/ru/
2    Брокерская компания «Alpha Сapital LTD».      сайттың болуы туралы ақпарат жоқ /
                                               нет  информации  о  наличии  сайта
3    Компания ТОО «Гамма»                      https: //my.gamma.example/a, www.gamma2.example
4    Компания «ZKL Invest»                     https://register.fca.org.uk/s/firm?id=1
* - в список включаются лица
5    не строка таблицы"""
    rows = registries.warning_rows(text)
    assert [a for a, _ in rows] == ["«Secvision Limited» (Trading Teck)", "Брокерская компания «Alpha Сapital LTD».", "Компания ТОО «Гамма»", "Компания «ZKL Invest»"]
    assert rows[1][1] == "" and registries.warning_sites(rows[2][1]) == ["my.gamma.example", "gamma2.example"]
    assert registries.warning_sites(rows[3][1]) == []  # сайт регулятора — не сайт компании
    assert registries.warning_names(rows[0][0]) == ["Secvision Limited", "Trading Teck"] and registries.warning_names("Lime FX (Rest Soft Ltd) и Prometheus Ltd (см. прим №1)") == ["Lime FX", "Rest Soft Ltd", "Prometheus Ltd"]
    assert registries.norm_name("Alpha Сapital LTD") == "alpha capital"  # русская «С» в латинском слове

    # без программы для PDF читается сохранённая таблица
    (tmp_path / "list.csv").write_text("№;Наименование;Сайт\n1;Компания «Omega Gold»;\n2;Beta;https://beta.example\n", encoding="utf-8-sig")
    mirror.put(autopilot.SOURCES, {})
    monkeypatch.setattr(autopilot, "FOLDER", tmp_path)
    assert len(autopilot.files_tick()) == 1
    ix = registries.index(api("GET", "/rest/v1/registry_entries")[1])
    [w] = registries.compare({"names": ["x1"], "bins": [], "domains": ["my.beta.example"]}, ix)
    assert w["status"] == "warning" and w["sure"] and "№ 2" in w["details"]
