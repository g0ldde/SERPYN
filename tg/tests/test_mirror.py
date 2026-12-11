"""Обрыв связи с сервером: паузы, отправка, файлы, уведомления, локальная копия, восстановление, резервные копии."""
import asyncio
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from serpin_tg import alerts, control, dbsync, media, mirror, notify
from serpin_tg.db import SessionLocal, session_scope
from serpin_tg.models import Channel, Message
from serpin_tg.settings import ConfigError, settings


def down(*a, **k):
    raise ConnectionError("нет связи")


@pytest.fixture(autouse=True)
def clean(fresh):
    import shutil
    for p in mirror.folder().glob("server_copy.db*"):
        p.unlink()
    for d in ("backup", "media_site"):
        shutil.rmtree(mirror.folder() / d, ignore_errors=True)


DDL = """
create table projects (id integer primary key, name text not null, fields json, created_at datetime);
create table project_links (id integer primary key, project_id integer not null references projects(id), target_type text);
create table dossier_edits (target_type text, target_id integer, data json, primary key (target_type, target_id));
create table reviews (id integer primary key, target_type text, target_id integer, aspect text, verdict text);
create table audit_log (id integer primary key, action text, before json);
create table alerts (id integer primary key, key text unique, type text, severity text, title text, body text, target_type text, target_id integer,
                     evidence json, created_by text);
create table web_access (user_id text primary key, email text, role text);
"""


@pytest.fixture()
def server(monkeypatch, tmp_path):
    """Сервер на SQLite: схемы нет, поэтому имена таблиц — без неё."""
    def use(name):
        eng = create_engine(f"sqlite:///{(tmp_path / name).as_posix()}")
        if not (tmp_path / name).exists():
            with eng.begin() as c:
                for q in DDL.split(";"):
                    if q.strip():
                        c.execute(text(q))
        monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{(tmp_path / name).as_posix()}")
        monkeypatch.setattr(control, "_eng", lambda: eng)
        return eng
    monkeypatch.setattr(control, "enabled", lambda: True)
    return use


def test_pause_kept_when_server_down(monkeypatch):
    monkeypatch.setattr(control, "enabled", lambda: True)
    mirror.put("chat_settings", {"5": [1, False]})
    monkeypatch.setattr(control, "_eng", down)
    assert control.chat_settings() == {5: (1, False)}


def test_row_written_during_push_is_not_lost(monkeypatch, tmp_path):
    url = f"sqlite:///{(tmp_path / 'srv.db').as_posix()}"
    monkeypatch.setattr(dbsync, "_down_until", 0.0)
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    dbsync.push()
    db = SessionLocal()
    db.add(Channel(tg_id=77, title="Во время отправки", type="group"))
    db.flush()
    time.sleep(0.1)
    t = threading.Thread(target=lambda: dbsync.push(verify=False))
    t.start()
    time.sleep(0.5)
    db.commit()
    db.close()
    t.join(40)
    dbsync.push(verify=False)
    with create_engine(url).connect() as c:
        assert c.execute(text("select count(*) from channels where tg_id = 77")).scalar() == 1


def test_media_sent_after_outage(monkeypatch, tmp_path):
    with session_scope() as db:
        db.add(Channel(id=1, tg_id=1, title="Ч", type="group"))
        db.flush()
        db.add(Message(id=1, channel_id=1, tg_message_id=1, date=datetime.utcnow(), text="x", msg_class="invest_call", extra={"media": "photo"}))
    eng = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    with eng.begin() as c:
        c.execute(text("create table media (target_type, target_id, kind, path, name, mime, size, caption, created_by)"))
    for k, v in {"MEDIA_DIR": str(tmp_path / "f"), "SUPABASE_URL": "http://x", "SUPABASE_SERVICE_KEY": "x"}.items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(control, "enabled", lambda: True)
    monkeypatch.setattr(control, "_t", lambda n: n)
    monkeypatch.setattr(control, "_eng", lambda: eng)
    monkeypatch.setattr(media, "_upload", down)
    assert media.store(1, b"123", ".jpg", "image/jpeg", None)["upload_error"]
    assert media.retry_uploads("telegram") == 0
    sent = []
    monkeypatch.setattr(media, "_upload", lambda path, data, mime: sent.append((path, data)))
    assert media.retry_uploads("whatsapp") == 0  # чужая площадка
    assert media.retry_uploads("telegram") == 1 and sent == [("tg/1/1.jpg", b"123")]
    assert media.retry_uploads("telegram") == 0  # второй раз не отправляется
    with eng.connect() as c:
        assert c.execute(text("select count(*), max(path) from media")).one() == (1, "tg/1/1.jpg")


def _burst(start, n=6, cls="invest_call"):
    with session_scope() as db:
        if db.get(Channel, 1) is None:
            db.add(Channel(id=1, tg_id=1, title="Ч", type="group"))
            db.flush()
        for i in range(n):
            db.add(Message(channel_id=1, tg_message_id=int(start.timestamp()) + i, date=start + timedelta(minutes=i), text="x", msg_class=cls))


def _types(now, **k):
    with session_scope() as db:
        return [x["key"] for x in alerts.local_rules(db, now, **k) if x["type"] == "posts_burst"]


def test_burst_found_after_outage():
    at = datetime(2026, 12, 1, 12)
    _burst(at)
    keys = {tuple(_types(at + timedelta(hours=h))) for h in (1, 30, 100)}
    assert keys == {("burst:1:2026-12-01",)}  # одно и то же уведомление, когда бы ни посчитали
    assert _types(at + timedelta(days=8)) == []
    _burst(at + timedelta(days=2))
    assert len(_types(at + timedelta(days=3))) == 2


def test_refuted_messages_do_not_count():
    at = datetime(2026, 12, 1, 12)
    _burst(at)
    with session_scope() as db:
        ids = [m.id for m in db.query(Message)]
    assert _types(at + timedelta(hours=1), refuted=set(ids[:2])) == []
    r = lambda i, v: {"id": i, "target_type": "message", "target_id": 9, "aspect": "ai", "verdict": v}
    mirror._store("reviews", {"1": r(1, "refute")}, True)
    assert mirror.refuted() == {9}
    mirror._store("reviews", {"1": r(1, "refute"), "2": r(2, "confirm")}, True)
    assert mirror.refuted() == set()  # действует последняя оценка


def test_alert_survives_outage(monkeypatch):
    _burst(datetime.utcnow() - timedelta(hours=2))
    monkeypatch.setattr(control, "enabled", lambda: True)
    monkeypatch.setattr(control, "_eng", down)
    with session_scope() as db:
        assert alerts.run(db) == 0
    assert len(mirror.outbox_unsent()) == 1
    with mirror._db() as c:  # прошло время
        c.execute("update outbox set found_at = '2026-12-01T10:00:00+00:00'")
    got = []
    monkeypatch.setattr(alerts, "save", lambda items: got.extend(items) or len(items))
    with session_scope() as db:
        assert alerts.run(db) == 1
        assert alerts.run(db) == 0  # повторно не уходит
    assert "01.12.2026 15:00 (Астана)" in got[0]["body"]


def test_bot_link(monkeypatch):
    for url in ("https://x.app/#aiqueue", "https://x.app/", "https://x.app"):
        monkeypatch.setattr(settings, "SITE_URL", url)
        assert notify.site_link(5) == "https://x.app/#alerts/5"


def test_copy_and_restore(server):
    one = server("one.db")
    with one.begin() as c:
        c.execute(text("insert into projects values (7, 'Проект', '{\"a\": 1}', '2026-12-01 10:00:00'), (8, 'Удалят', null, null)"))
        c.execute(text("insert into project_links values (3, 7, 'channel')"))
        c.execute(text("insert into dossier_edits values ('channel', 1, '{\"city\": \"Алматы\"}')"))
        c.execute(text("insert into audit_log values (1, 'insert', null)"))
        c.execute(text("insert into web_access values ('u', 'a@b.kz', 'admin')"))
    mirror.pull()
    with one.begin() as c:
        c.execute(text("delete from projects where id = 8"))
        c.execute(text("insert into audit_log values (2, 'delete', '{\"x\": 2}')"))
    assert mirror.pull()["audit_log"] == 1  # журнал — только новые строки
    assert [r["id"] for r in mirror.rows("projects")] == [7] and len(mirror.rows("projects", gone=True)) == 2

    two = server("two.db")  # новый пустой проект Supabase
    with pytest.raises(ConfigError):
        mirror.pull()  # пустая база не затирает копию
    assert len(mirror.rows("projects")) == 1
    r = mirror.restore(lambda *_: None)
    assert r["projects"] == 1 and r["audit_log"] == 2
    with two.connect() as c:
        assert c.execute(text("select id, name, fields from projects")).all() == [(7, "Проект", '{"a": 1}')]
        assert c.execute(text("select before from audit_log order by id")).scalars().all() == [None, '{"x": 2}']  # NULL остался NULL
        assert c.execute(text("select count(*) from web_access")).scalar() == 0
    assert mirror.restore(lambda *_: None)["projects"] == 0  # повтор безопасен
    mirror.pull()


def test_restore_refuses_filled_base(server):
    with server("one.db").begin() as c:
        c.execute(text("insert into projects values (1, 'Старый', null, null)"))
    mirror.pull()
    with server("two.db").begin() as c:
        c.execute(text("insert into projects values (1, 'Чужой', null, null)"))
    with pytest.raises(ConfigError):
        mirror.restore(lambda *_: None)


def test_suddenly_empty_table_keeps_copy(server):
    eng = server("one.db")
    with eng.begin() as c:
        c.execute(text("insert into projects (id, name) values (1, 'а'), (2, 'б'), (3, 'в')"))
    mirror.pull()
    with eng.begin() as c:
        c.execute(text("delete from projects"))
    mirror.pull()
    assert len(mirror.rows("projects")) == 3


def test_media_path_cannot_escape():
    base = mirror.folder() / "media_site"
    assert mirror._inside(base, "../../x") is None and mirror._inside(base, "C:/Windows/x") is None
    assert mirror._inside(base, "project/1/a.jpg")


def test_backup_daily_and_rotation():
    for i in range(1, 10):
        assert mirror.backup(f"2026-12-{i:02d}")
    root = mirror.folder() / "backup"
    assert sorted(d.name for d in root.iterdir()) == [f"2026-12-{i:02d}" for i in range(3, 10)]
    assert mirror.backup("2026-12-09") is None  # за этот день уже есть
    with sqlite3.connect(root / "2026-12-09" / "tg.db") as c:
        assert c.execute("select count(*) from channels").fetchone() == (0,)


def test_interrupted_join_calls_unstick(monkeypatch):
    from serpin_tg.collector import Collector
    called = []
    monkeypatch.setattr(control, "enabled", lambda: True)
    monkeypatch.setattr(control, "unstick", lambda: called.append(1))
    monkeypatch.setattr(control, "joins_today", lambda: 0)
    monkeypatch.setattr(control, "approved", lambda n: [])
    assert asyncio.run(Collector.__new__(Collector).process_joins([], 1)) == 0 and called
