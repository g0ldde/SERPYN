"""Синхронизация локальной базы с сервером (здесь «сервер» — второй файл SQLite): всё, только изменённое, защита чужих таблиц."""
from datetime import datetime

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, select

from serpin_tg import dbsync
from serpin_tg.db import Base, make_engine, session_scope
from serpin_tg.models import Channel, Message
from serpin_tg.settings import ConfigError, safe_url, settings


def seed(n: int) -> None:
    with session_scope() as db:
        db.add(Channel(id=7, tg_id=3327856932, title="Чат", type="supergroup"))
        db.flush()
        db.add_all(Message(id=i, channel_id=7, tg_message_id=i, date=datetime(2026, 11, 1), text=f"сообщение {i}", filter_status="queued",
                           extra={"media": "photo"}) for i in range(1, n + 1))


@pytest.fixture()
def server(fresh, monkeypatch):
    path = fresh / "server.db"
    path.unlink(missing_ok=True)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(dbsync, "OVERLAP", 0)  # тест считает отправленные строки точно; перекрытие проверяет test_mirror
    return make_engine(settings.server_url)


def test_push_all_then_only_changed(server):
    seed(2501)
    r = dbsync.push()
    assert r["sent"]["messages"] == 2501 and r["match"]["messages"] == "2501 = 2501" and r["mode"] == "всё"
    with server.connect() as c:
        row = c.execute(select(Message.__table__).where(Message.__table__.c.id == 2501)).mappings().one()
        assert row["extra"] == {"media": "photo"}
        assert c.execute(select(Channel.__table__.c.tg_id)).scalar() == 3327856932  # id Telegram > 2^31

    with session_scope() as db:  # AI разобрал одно сообщение
        x = db.get(Message, 5)
        x.msg_class, x.filter_status = "invest_call", "done"
    r2 = dbsync.push()
    assert r2["sent"]["messages"] == 1 and r2["sent"]["channels"] == 0
    with server.connect() as c:
        assert c.execute(select(Message.__table__.c.msg_class).where(Message.__table__.c.id == 5)).scalar() == "invest_call"


def test_without_server(fresh, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    with pytest.raises(ConfigError):
        dbsync.push()
    monkeypatch.setattr(settings, "SYNC_TO_SERVER", True)
    assert dbsync.maybe_push(lambda *_: None) is None  # без сервера сбор просто работает локально


def test_unreachable_server_does_not_break_collection(fresh, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://u:p@127.0.0.1:1/db")
    monkeypatch.setattr(settings, "SYNC_TO_SERVER", True)
    said = []
    assert dbsync.maybe_push(said.append) is None and "сохранены локально" in said[0]


def test_foreign_tables_detected(tmp_path):
    eng = make_engine(f"sqlite:///{(tmp_path / 'foreign.db').as_posix()}")
    meta = MetaData()
    Table("messages", meta, Column("id", Integer, primary_key=True), Column("body", String(10)))
    meta.create_all(eng)
    bad = dbsync.conflicts(eng)
    assert bad and bad[0].startswith("messages")


def test_urls():
    assert settings.resolve_db("postgresql://u:p@h:5432/db").startswith("postgresql+psycopg://")
    assert settings.resolve_db("postgres://u:p@h/db").startswith("postgresql+psycopg://")
    assert settings.resolve_db("mysql://u:p@h:3306/db").startswith("mysql+pymysql://")
    with pytest.raises(ConfigError):
        settings.resolve_db("https://abc.supabase.co")
    assert "секрет" not in safe_url("postgresql+psycopg://user:секрет@host/db")
