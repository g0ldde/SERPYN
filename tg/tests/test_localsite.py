"""Локальный сайт: чтение базы, запись, доступ только своим, действие на сборщики."""
import http.client
import json
import logging
import threading
from datetime import datetime

import pytest

from serpin_tg import control, localsite, mirror
from serpin_tg.db import session_scope
from serpin_tg.dbsync import OneLineOutage
from serpin_tg.models import Channel, Message


@pytest.fixture()
def api(fresh):
    import shutil
    for p in [*mirror.folder().glob("server_copy.db*"), *mirror.folder().glob("local_site.db*")]:
        p.unlink()
    shutil.rmtree(mirror.folder() / "media_site", ignore_errors=True)
    with session_scope() as db:
        db.add(Channel(id=1, tg_id=1, title="Чат", type="group"))
        db.flush()
        db.add_all([Message(channel_id=1, tg_message_id=i, date=datetime(2026, 12, 1), text=f"т{i}") for i in range(5)])
    srv = localsite.make(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def call(method, path, body=None, auth=localsite.TOKEN, **headers):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
        c.request(method, path, data, {**({"Authorization": f"Bearer {auth}"} if auth else {}), **headers})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw) if "json" in r.headers["Content-Type"] else raw
    yield call
    srv.shutdown()
    srv.server_close()


def test_reads_collected(api):
    st, rows = api("GET", "/rest/v1/messages?select=*&order=id", Range="1-2")
    assert st == 200 and [r["text"] for r in rows] == ["т1", "т2"]
    mark = rows[0]["updated_at"]
    assert len(api("GET", f"/rest/v1/messages?select=*&updated_at=gte.{mark}")[1]) == 5
    assert api("GET", "/rest/v1/messages?select=*&updated_at=gte.2099-01-01T00:00:00")[1] == []
    assert api("GET", "/rest/v1/sync_state?select=*")[0] == 404


def test_only_own(api):
    assert api("GET", "/rest/v1/messages", auth=None)[0] == 401
    assert api("GET", "/rest/v1/messages", Host="evil.example")[0] == 403
    assert api("GET", "/../tg/.env", auth=None)[0] == 404 and api("GET", "/%2e%2e/.env", auth=None)[0] == 404
    assert api("GET", "/config.js", auth=None)[1].startswith(b"window.SERPIN_CONFIG")


def test_writes(api):
    _, [p] = api("POST", "/rest/v1/projects", {"name": "П"})
    assert p["id"] == 1 and p["status"] == "active" and p["created_by"] == localsite.EMAIL
    api("POST", "/rest/v1/project_links", {"project_id": 1, "target_type": "channel", "target_id": 1})
    st, e = api("POST", "/rest/v1/project_links", {"project_id": 1, "target_type": "channel", "target_id": 1})
    assert st == 409 and e["code"] == "23505"
    assert api("PATCH", "/rest/v1/projects?id=eq.1", {"city": "Алматы"})[1][0]["city"] == "Алматы"
    assert api("PATCH", "/rest/v1/projects", {"city": "x"})[0] == 400  # без условия — нельзя
    for city in ("А", "Б"):
        api("POST", "/rest/v1/dossier_edits?on_conflict=target_type,target_id", {"target_type": "channel", "target_id": 1, "data": {"city": city}})
    assert [r["data"]["city"] for r in api("GET", "/rest/v1/dossier_edits")[1]] == ["Б"]
    api("DELETE", "/rest/v1/projects?id=eq.1")
    assert api("GET", "/rest/v1/projects")[1] == [] and api("GET", "/rest/v1/project_links")[1] == []
    assert api("POST", "/rest/v1/projects", {"name": "Н"})[1][0]["id"] == 2  # номер удалённого не повторяется
    log = api("GET", "/rest/v1/audit_log?order=at.desc&limit=2")[1]
    assert [x["action"] for x in log] == ["insert", "delete"]


def test_pause_reaches_collector(api, monkeypatch):
    api("POST", "/rest/v1/chat_settings?on_conflict=channel_id", {"channel_id": 1, "priority": 1, "enabled": False})
    monkeypatch.setattr(control, "enabled", lambda: True)
    monkeypatch.setattr(control, "_eng", lambda: (_ for _ in ()).throw(ConnectionError("нет")))
    assert control.chat_settings() == {1: (1, False)}


def test_collector_alerts_visible_once(api):
    mirror.outbox_add([{"key": "k", "type": "t", "severity": "high", "title": "T", "body": "b", "target_type": None, "target_id": None, "evidence": []}])
    _, [a] = api("GET", "/rest/v1/alerts")
    api("PATCH", f"/rest/v1/alerts?id=eq.{a['id']}", {"status": "closed"})
    assert [x["status"] for x in api("GET", "/rest/v1/alerts")[1]] == ["closed"]


def test_files(api):
    assert api("POST", "/storage/v1/object/serpin-media/project/1/a.jpg", b"123")[0] == 200
    _, s = api("POST", "/storage/v1/object/sign/serpin-media/project/1/a.jpg", {"expiresIn": 1})
    assert api("GET", "/storage/v1" + s["signedURL"], auth=None) == (200, b"123")
    assert api("GET", "/storage/v1/object/local/project/1/a.jpg?token=x", auth=None)[0] == 401
    assert api("POST", "/storage/v1/object/serpin-media/../../x", b"1")[0] == 404


def test_outage_logged_once():
    f = OneLineOutage()
    rec = lambda: logging.LogRecord("serpin.control", 30, "", 0, "Настройки: %s", ("connection failed: много строк",), None)
    a = rec()
    assert f.filter(a) and "работаем локально" in a.getMessage()
    assert not f.filter(rec())
    assert f.filter(logging.LogRecord("serpin.control", 30, "", 0, "другое", (), None))


def test_collectors_launch(tmp_path, monkeypatch):
    """Кнопка «Запустить сбор»: открывает run.bat один раз; пока окно держит замок, второе нажатие ничего не запускает."""
    from serpin_tg import launcher
    opened = []
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.setattr(launcher.os, "startfile", lambda p: opened.append(p), raising=False)
    bat = tmp_path / "run.bat"
    bat.write_text("@echo off")
    monkeypatch.setattr(launcher, "BATS", {"telegram": bat, "whatsapp": bat})
    monkeypatch.setattr(launcher, "LOCKS", {"telegram": tmp_path / "tg.lock", "whatsapp": tmp_path / "wa.lock"})
    monkeypatch.setattr(launcher, "_started", {})
    assert not any(s["running"] or s["starting"] for s in launcher.status())
    launcher.start(["telegram"])
    launcher.start(["telegram"])  # повторное нажатие, пока окно открывается
    assert len(opened) == 1 and next(s for s in launcher.status() if s["key"] == "telegram")["starting"]
    with launcher.Lock(launcher.LOCKS["whatsapp"]):  # окно WhatsApp уже работает
        assert next(s for s in launcher.status() if s["key"] == "whatsapp")["running"]
        launcher.start(["whatsapp"])
    assert len(opened) == 1
    import pytest
    with pytest.raises(ValueError):
        launcher.start(["evil"])
