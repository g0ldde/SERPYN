"""Весь путь без сети: поддельный клиент Telegram → БД пачками → фильтр → очередь → AI (Claude Code / API / правила) → отчёт."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from openpyxl import load_workbook
from sqlalchemy import func, select
from telethon.tl import types as t

from serpin_tg import ai, report
from serpin_tg.collector import Collector, normalize_phone
from serpin_tg.db import add_missing_columns, session_scope
from serpin_tg.models import Channel, ChannelSnapshot, JoinQueue, Membership, Message, Person

NOW = datetime.now(timezone.utc)
IRA = t.User(id=1001, username="operator_a1", first_name="Ира")
NEW = t.User(id=1002, username="operator_b2", first_name="Надя")
GROUP = t.Channel(id=3327856932, title="Команда Альфа KZ", photo=t.ChatPhotoEmpty(), date=None, megagroup=True)
NEWS = t.Channel(id=600, title="ALPHA LAB", photo=t.ChatPhotoEmpty(), date=None, username="AlphaLabDemo", broadcast=True)
FRIEND = t.User(id=900, first_name="Друг")


def msg(i, text, sender=None, ago=0, **kw):
    x = t.Message(id=i, peer_id=t.PeerChannel(1), date=NOW - timedelta(hours=ago), message=text, **kw)
    x._sender = sender
    return x


class FakeClient:
    def __init__(self):
        self.history = {
            GROUP.id: [msg(1, "Мы заходим в компанию надолго! Регистрация у @operator_a1", IRA, 50),
                       msg(2, "Доброе утро, на чем вы тут зарабатываете?", NEW, 3),
                       msg(3, "Получается от 1% в день до 10% за 3 дня.", IRA, 2, reply_to=t.MessageReplyHeader(reply_to_msg_id=2)),
                       msg(4, "Новый вывод на кошелёк", IRA, 1, media=t.MessageMediaPhoto(photo=t.PhotoEmpty(id=5))),
                       msg(5, "Хорошего настроения друзья!", NEW, 0.5)],
            NEWS.id: [msg(10, "Тариф Boost до 25% в месяц, квота ограничена. Канал занятий: https://t.me/alpha_lab_lesson", None, 5)],
            FRIEND.id: [msg(20, "личное", FRIEND, 1)],
        }

    async def connect(self):
        return None

    async def disconnect(self):
        return None

    async def is_user_authorized(self):
        return True

    async def iter_dialogs(self):
        for e in (GROUP, NEWS, FRIEND):
            yield SimpleNamespace(entity=e)

    async def iter_messages(self, entity, limit=None, min_id=0):
        for x in sorted(self.history[entity.id], key=lambda m: -m.id):
            if x.id > min_id and x.id != 1:  # 1 — старый закреп, в историю не попадает
                yield x

    async def iter_participants(self, entity, filter=None, limit=None):
        if filter is not None and entity.id == GROUP.id:
            u = IRA
            u.participant = t.ChannelParticipantAdmin(user_id=IRA.id, promoted_by=1, date=NOW, admin_rights=t.ChatAdminRights(), rank=None)
            yield u

    async def get_messages(self, entity, ids=None):
        return next(x for x in self.history[entity.id] if x.id == ids)

    async def __call__(self, request):
        if type(request).__name__ == "GetFullUserRequest":
            return SimpleNamespace(full_user=SimpleNamespace(about="Наставник по пассивному доходу"))
        pinned = 1 if request.channel.id == GROUP.id else None
        return SimpleNamespace(full_chat=SimpleNamespace(about="Чат партнёров", participants_count=4967, pinned_msg_id=pinned))


def collect(client=None):
    col = Collector(client or FakeClient())
    return col, asyncio.run(col.collect())


def test_collect_and_filter(fresh):
    _, total = collect()
    assert total["saved"] == 6  # 5 в группе (включая закреп) + 1 в канале; личный чат не собран
    with session_scope() as db:
        rows = {x.tg_message_id: x for x in db.scalars(select(Message))}
        assert rows[3].reply_to_msg_id == 2 and rows[4].extra["media"] == "photo"
        assert rows[5].filter_status == "skipped" and rows[5].msg_class == "neutral"
        assert rows[3].filter_status == "queued" and rows[10].filter_status == "queued"
        assert db.scalars(select(Channel).where(Channel.tg_id == GROUP.id)).one().pinned_msg_id == 1
        ira = db.scalars(select(Person).where(Person.tg_user_id == IRA.id)).one()
        assert db.scalars(select(Membership).where(Membership.person_id == ira.id)).one().role == "admin"
        assert ira.bio == "Наставник по пассивному доходу"  # «о себе» берётся у админов
        assert db.scalar(select(func.count()).select_from(ChannelSnapshot)) == 2  # снимок числа участников на каждый чат
        assert db.scalar(select(JoinQueue.target)) == "@alpha_lab_lesson"
    raw = list((fresh / "archive" / "telegram_messages").glob("*.jsonl"))[0].read_text(encoding="utf-8").splitlines()
    assert len(raw) == 6 and json.loads(raw[0])["channel"]
    _, again = collect()
    assert again["saved"] == 0  # повторный проход не дублирует


def test_manual_batch_with_context(fresh):
    collect()
    path = fresh / "batch" / "b.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with session_scope() as db:
        n = ai.export_batch(db, path)
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    chats = json.loads(path.with_suffix(".chats.json").read_text(encoding="utf-8"))
    reply = next(i for i in items if "1% в день" in i["text"])
    assert n == len(items) and reply["reply_to"][0]["text"].startswith("Доброе утро")
    assert any(c["pinned"] and c["pinned"].startswith("Мы заходим") and "@operator_a1" in c["admins"] for c in chats.values())
    res = [{"id": i["id"], "msg_class": "invest_call", "confidence": 0.9, "lang": "ru",
            "signs": [{"code": "S1", "quote": "от 1% в день до 10% за 3 дня"}, {"code": "S3", "quote": "выдумка"}]} if "1% в день" in i["text"]
           else {"id": i["id"], "msg_class": "neutral", "confidence": 0.6, "lang": "ru", "signs": []} for i in items]
    out = path.with_suffix(".result.jsonl")
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in res) + "\n{битая", encoding="utf-8")
    with session_scope() as db:
        r = ai.import_batch(db, out)
    assert r["imported"] == len(items) and r["dropped_signs"] == 1 and len(r["errors"]) == 1 and r["queued"] == 0
    with session_scope() as db:
        x = db.scalars(select(Message).where(Message.tg_message_id == 3)).one()
        assert (x.msg_class, x.ai_signs, x.filter_status) == ("invest_call", {"S1": "от 1% в день до 10% за 3 дня"}, "done")
        folder, text = report.build(db)
    ws = load_workbook(folder / "report.xlsx")["Подозрительные"]
    assert ws.max_row == 2 and ws.cell(row=2, column=3).value == f"https://t.me/c/{GROUP.id}/3"
    assert "Отправлено в AI" in load_workbook(folder / "report.xlsx").sheetnames and "Подозрительные по AI" in text


def test_claude_api_path_uses_context(fresh, monkeypatch):
    collect()
    seen = {}

    def fake(system, user):
        seen["user"] = user
        lines = [json.loads(line) for line in user.split("<messages>\n")[1].split("\n</messages>")[0].splitlines()]
        return {"results": [{"i": x["i"], "msg_class": "invest_call", "confidence": 0.8, "lang": "ru", "signs": []} for x in lines[:-1]]}

    monkeypatch.setattr(ai.settings, "AI_PROVIDER", "claude")
    monkeypatch.setattr(ai.settings, "ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(ai, "call_claude", fake)
    with session_scope() as db:
        r = ai.process(db)
    assert r["engine"] == "claude" and r["fallback"] == 1 and r["queued"] == 0  # последний без ответа → правила
    assert "<chat id=" in seen["user"] and "Закреп: Мы заходим" in seen["user"] and '"reply_to"' in seen["user"]


def test_old_pinned_does_not_pull_whole_history(fresh):
    """Регрессия: в чате нет сообщений за HISTORY_DAYS, сохранён только старый закреп — следующий сбор не должен выкачивать всё после него."""
    old_chat = t.Channel(id=700, title="Старый чат", photo=t.ChatPhotoEmpty(), date=None, megagroup=True)

    class OldClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.history = {700: [msg(i, f"старое {i}", ago=24 * 400 - i) for i in range(1, 300)]}

        async def iter_dialogs(self):
            yield SimpleNamespace(entity=old_chat)

        async def iter_messages(self, entity, limit=None, min_id=0):
            for x in sorted(self.history[700], key=lambda m: -m.id):
                if x.id > min_id:
                    yield x

        async def iter_participants(self, entity, filter=None, limit=None):
            return
            yield

        async def __call__(self, request):
            return SimpleNamespace(full_chat=SimpleNamespace(about=None, participants_count=10, pinned_msg_id=5))

    _, first = collect(OldClient())
    _, second = collect(OldClient())
    assert first["saved"] == 1 and second["saved"] == 0  # только закреп, история старше 30 дней не тянется


def test_rules_provider(fresh, monkeypatch):
    collect()
    monkeypatch.setattr(ai.settings, "AI_PROVIDER", "rules")
    with session_scope() as db:
        r = ai.process(db)
        assert r["engine"] == "rules" and r["processed"] > 0 and r["queued"] == 0


def test_phone_and_migration(fresh):
    assert normalize_phone("7010004176") == normalize_phone("8 701 000 41 76") == "+77010004176"
    assert add_missing_columns() == []  # схема актуальна
