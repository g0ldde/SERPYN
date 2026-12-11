"""Кнопка «Отправить на анализ»: разбор очереди, отказы, ход выполнения, доступ чужого текста ни к чему."""
import json
import subprocess
import time
from datetime import datetime

import pytest

from serpin_tg import ai, analyze, localsite, mirror
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, Message
from serpin_tg.settings import settings

TEXT = "Гарантированный доход 2% в день, вложи сегодня"


@pytest.fixture()
def queue(fresh, monkeypatch):
    for p in [*mirror.folder().glob("server_copy.db*"), *mirror.folder().glob("local_site.db*")]:
        p.unlink()
    with session_scope() as db:
        db.add(Channel(id=1, tg_id=1, title="Чат", type="group", platform="telegram"))
        db.flush()
        db.add_all([Message(channel_id=1, tg_message_id=i, date=datetime(2026, 12, 1, 0, i), text=f"{TEXT} №{i}", reply_to_msg_id=None, filter_status="queued") for i in range(7)])
    monkeypatch.setattr(settings, "AI_BATCH", 3)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(analyze, "engine", lambda fresh=False: {"ready": True, "engine": "тест", "hint": None})


def answer(user, skip=(), quote="Гарантированный доход 2% в день"):
    items = [json.loads(x) for x in user.split("<messages>\n")[1].split("\n</messages>")[0].splitlines()]
    return {"results": [{"i": m["i"], "msg_class": "invest_call", "confidence": 0.9, "lang": "ru", "signs": [{"code": "S1", "quote": quote}]}
                        for m in items if m["i"] not in skip]}


def left():
    with session_scope() as db:
        return len(ai.queued(db))


def test_whole_queue_with_progress(queue, monkeypatch):
    monkeypatch.setattr(analyze, "_ask", lambda u: answer(u))
    seen = []
    r = analyze.run(progress=lambda d, t: seen.append((d, t)))
    assert seen == [(0, 7), (3, 7), (6, 7), (7, 7)] and r["done"] == 7 and left() == 0
    with session_scope() as db:
        m = db.query(Message).first()
        assert m.msg_class == "invest_call" and m.ai_signs == {"S1": "Гарантированный доход 2% в день"} and m.ai_engine == analyze.label()
    assert "Разобрано 7 из 7" in analyze.summary(r)


def test_limit_missing_answers_and_invented_quotes(queue, monkeypatch):
    monkeypatch.setattr(analyze, "_ask", lambda u: answer(u, skip=(0,), quote="такого в тексте нет"))
    r = analyze.run(limit=3)
    assert r["done"] == 2 and r["no_answer"] == 1 and r["dropped_signs"] == 2 and left() == 5  # без ответа — остаётся в очереди


def test_limit_of_claude_keeps_done(queue, monkeypatch):
    calls = []

    def ask(u):
        calls.append(1)
        if len(calls) > 1:
            raise analyze.NotReady(analyze._explain("Claude usage limit reached"))
        return answer(u)
    monkeypatch.setattr(analyze, "_ask", ask)
    r = analyze.run()
    assert r["done"] == 3 and left() == 4 and "Лимит" in r["stopped"]


def test_garbage_twice_stops(queue, monkeypatch):
    monkeypatch.setattr(analyze, "_ask", lambda u: {"results": "нет"})
    r = analyze.run()
    assert r["done"] == 0 and left() == 7 and r["stopped"]


def test_only_one_at_a_time(queue):
    with analyze._single():
        with pytest.raises(analyze.NotReady, match="уже идёт"):
            analyze.run()


def test_db_is_free_while_waiting(queue, monkeypatch):
    ids = iter(range(1000, 2000))

    def ask(u):  # сборщик пишет, пока модель думает
        with session_scope() as db:
            db.add(Message(channel_id=1, tg_message_id=next(ids), date=datetime(2026, 12, 2), text="привет"))
        return answer(u)
    monkeypatch.setattr(analyze, "_ask", ask)
    assert analyze.run()["done"] == 7


def test_claude_code_gets_no_tools_and_no_keys(queue, monkeypatch):
    got = {}

    def fake(cmd, **kw):
        got.update(cmd=cmd, **kw)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "```json\n" + json.dumps(answer(kw["input"])) + "\n```"}), "")
    monkeypatch.setattr(analyze, "find_cli", lambda: "claude.exe")
    monkeypatch.setattr(analyze.subprocess, "run", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    assert analyze.run()["done"] == 7
    i = got["cmd"].index("--tools")
    assert got["cmd"][i + 1] == "" and "--strict-mcp-config" in got["cmd"] and TEXT not in " ".join(got["cmd"])
    assert not [k for k in got["env"] if k.upper().startswith(("CLAUDE", "ANTHROPIC"))]


def test_local_site_button(queue, monkeypatch):
    localsite.seed()
    monkeypatch.setattr(analyze, "_ask", lambda u: (time.sleep(0.1), answer(u))[1])
    [row] = localsite.write("POST", "ai_commands", [], {"max_messages": None})
    with pytest.raises(localsite.Refused, match="уже идёт"):
        localsite.write("POST", "ai_commands", [], {"max_messages": 100})
    for _ in range(100):
        [row] = localsite.table("ai_commands")
        if row["status"] == "done":
            break
        time.sleep(0.05)
    assert row["status"] == "done" and row["done"] == row["total"] == 7 and left() == 0
    with localsite._db() as c:
        localsite._put(c, "ai_commands", {**row, "status": "running"})
    localsite._interrupted()
    assert localsite.table("ai_commands")[0]["status"] == "failed"


def test_expired_login_tells_what_to_do(queue, monkeypatch):
    out = json.dumps({"is_error": True, "result": "Failed to authenticate: this login reached its time limit. Run `claude auth login`"})
    monkeypatch.setattr(analyze, "find_cli", lambda: "claude.exe")
    monkeypatch.setattr(analyze.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, out, ""))
    rows = []
    analyze.job(None, lambda **f: rows.append(f))
    assert rows[-1]["status"] == "failed" and "ai_login.bat" in rows[-1]["result"] and left() == 7


def test_same_text_is_asked_once_and_remembered(queue, monkeypatch):
    long = "Привет! Я в международной компании, которая стремительно растёт, расскажу как это работает"
    asked = []

    def ask(u):
        asked.append(len(u.split("<messages>\n")[1].splitlines()) - 1)
        return answer(u, quote="Привет! Я в международной компании")
    monkeypatch.setattr(analyze, "_ask", ask)

    def add(first, texts, **kw):
        with session_scope() as db:
            db.add_all([Message(channel_id=1, tg_message_id=first + i, date=datetime(2026, 12, 3), text=t, filter_status="queued", **kw) for i, t in enumerate(texts)])
    with session_scope() as db:
        db.query(Message).delete()
    add(100, [long, long + " 🌍", long.upper()])
    r = analyze.run()
    assert asked == [1] and r["done"] == 3 and r["copies"] == 2
    with session_scope() as db:
        assert {(m.msg_class, tuple(m.ai_signs)) for m in db.query(Message)} == {("invest_call", ("S1",))}
    add(200, [long])  # новая копия — по тому же решению, без AI
    assert analyze.run()["done"] == 1 and asked == [1]
    add(300, [long], reply_to_msg_id=5)  # ответ на чужое сообщение — отдельно
    add(400, ["Супер", "Супер"])
    analyze.run()
    assert asked == [1, 3]
    monkeypatch.setattr(analyze, "label", lambda: "новые правила")  # правила изменились — прежнее решение не действует
    add(500, [long])
    analyze.run()
    assert asked == [1, 3, 1]


def test_neutral_has_no_signs(queue):
    with session_scope() as db:
        d = ai.apply(db, db.query(Message).first(), "neutral", 0.9, {"S1": "Гарантированный доход 2% в день"}, "x")
    assert d["signs"] == {}
