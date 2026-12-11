"""Сервер БД недоступен или сменился: сбор продолжается, данные не теряются."""
import time

import pytest
from sqlalchemy.exc import OperationalError

from serpin_tg import control, dbsync
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, JoinQueue, SyncState
from serpin_tg.settings import settings


def _raise(*a, **k):
    raise OperationalError("connect", {}, Exception("нет связи"))


def test_found_links_survive_outage(fresh, monkeypatch):
    with session_scope() as db:
        db.add_all([JoinQueue(target=f"@chat_{i}") for i in range(3)])
    monkeypatch.setattr(control, "enabled", lambda: True)
    got = []

    def flaky(link, **k):
        if len(got) == 1:
            _raise()
        got.append(link)
        return link, True
    monkeypatch.setattr(control, "add", flaky)
    assert control.push_found() == 1  # первая ушла, на второй связь пропала — не упали
    monkeypatch.setattr(control, "add", lambda link, **k: (got.append(link) or link, True))
    assert control.push_found() == 2 and len(got) == 3 and len(set(got)) == 3  # остальные — без потерь и повторов


def test_pause_after_failed_connect(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setattr(dbsync, "_down_until", 0.0)
    with pytest.raises(OperationalError):
        dbsync.server_engine().connect()
    t = time.perf_counter()
    with pytest.raises(dbsync.ServerDown):  # второй вызов — сразу, без ожидания таймаута
        dbsync.server_engine()
    assert time.perf_counter() - t < 0.1
    monkeypatch.setattr(dbsync, "_down_until", 0.0)
    dbsync.server_engine()  # пауза прошла — снова пробуем


def test_new_server_gets_everything(fresh, monkeypatch, tmp_path):
    with session_scope() as db:
        db.add(Channel(tg_id=1, title="Старый чат", type="group"))
    monkeypatch.setattr(dbsync, "_down_until", 0.0)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{(tmp_path / 'one.db').as_posix()}")
    monkeypatch.setattr(dbsync, "OVERLAP", 0)
    time.sleep(0.05)  # часы Windows идут шагом ~16 мс: строка должна быть строго раньше отправки
    assert dbsync.push()["sent"]["channels"] == 1
    assert dbsync.push()["sent"]["channels"] == 0  # тот же сервер — только изменённое
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{(tmp_path / 'two.db').as_posix()}")
    r = dbsync.push()  # другой сервер — всё, включая старые строки
    assert r["sent"]["channels"] == 1 and "локально" not in r["match"]["channels"]
    with session_scope() as db:
        assert db.get(SyncState, "server_fp") is not None
