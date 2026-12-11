"""Полнота сбора, теги и категории, очередь чатов, вступление — без сети, на настоящих типах Telethon."""
import asyncio
from datetime import datetime, timezone

from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as t

from serpin_tg import control, mapping, tagging
from serpin_tg.collector import Collector
from serpin_tg.db import session_scope
from serpin_tg.models import Identifier, IdentifierOccurrence, Message
from serpin_tg.store import Store

NOW = datetime.now(timezone.utc)


def test_hidden_links_and_media():
    m = t.Message(id=1, peer_id=t.PeerChannel(1), date=NOW, message="Жми сюда",
                  entities=[t.MessageEntityTextUrl(offset=0, length=4, url="https://profit-x.example/?ref=777")],
                  media=t.MessageMediaContact(phone_number="77011234567", first_name="Менеджер", last_name="", vcard="", user_id=0))
    ex = mapping.message_extra(m)
    assert ex["hidden_urls"] == ["https://profit-x.example/?ref=777"]
    assert ex["contact"] == {"phone": "77011234567", "name": "Менеджер"}
    poll = t.MessageMediaPoll(poll=t.Poll(id=1, question=t.TextWithEntities("Сколько вложите?", []),
                                          answers=[t.PollAnswer(t.TextWithEntities("100$", []), b"1")]), results=t.PollResults())
    assert mapping.media_details(poll)["poll"]["answers"] == ["100$"]


def test_flags():
    u = t.User(id=5, username="boss", scam=True, verified=False, premium=True, lang_code="ru")
    f = mapping.person_fields(u)
    assert f["extra"] == {"scam": True, "premium": True, "lang": "ru"}
    ch = t.Channel(id=7, title="X", photo=t.ChatPhotoEmpty(), date=NOW, fake=True, megagroup=True)
    assert mapping.channel_extra(ch)["fake"] is True


def test_tags_and_category():
    tags = tagging.tags_for("Пассивный доход в USDT! Бонус за каждого приглашённого, первая линия 10%", {"referral_link"})
    assert {"passive_income", "crypto_payment", "referral_bonus", "first_line", "ref_link"} <= set(tags)
    assert tagging.category_for("invest_call", {"S1": "a", "S3": "b", "S6": "c"}, tags) == "CRYPTO_PYRAMID"
    assert tagging.category_for("recruit_call", {"S9": "a"}, ["team_building"]) == "MLM_SCAM"
    assert tagging.category_for("victim_complaint", {}, [], "Уже месяц не выводят деньги") == "PONZI"
    assert tagging.category_for("neutral", {"S1": "x"}, tags) is None


def test_normalize_target():
    assert control.normalize_target("https://t.me/AlphaLabDemo") == "@alphalabdemo"
    assert control.normalize_target("@alpha_lab") == "@alpha_lab"
    assert control.normalize_target("t.me/+AbCdEf123456") == "+AbCdEf123456"
    assert control.normalize_target("https://t.me/joinchat/AbCdEf123456") == "+AbCdEf123456"
    assert control.normalize_target("https://t.me/AlphaLabDemo/123") == "@alphalabdemo"
    assert control.normalize_target("https://example.com") is None


def test_edit_and_delete(fresh):
    with session_scope() as db:
        st = Store(db, [])
        ch = st.channel(tg_id=1, username="grp", title="Группа", type="supergroup")
        st.message(ch, tg_message_id=10, date=datetime.utcnow(), text="Привет")
        st.finish()
    with session_scope() as db:
        assert Store(db, []).edit(1, 10, "Пиши в лс: https://t.me/+AbCdEf123456 доход 5% в день", None, "2026-11-19T10:00:00")
    with session_scope() as db:
        x = db.scalars(select(Message)).one()
        assert x.filter_status == "pending" and x.extra["edits"][0]["text"] == "Привет"  # прежний текст сохранён
        assert db.scalar(select(Identifier.value_normalized).join(IdentifierOccurrence)) == "https://t.me/+AbCdEf123456"
        assert Store(db, []).mark_deleted(1, [10]) == 1
    with session_scope() as db:
        assert "deleted_at" in db.scalars(select(Message)).one().extra  # не стёрто, а помечено


class JoinClient:
    def __init__(self, error=None):
        self.error, self.calls = error, []

    async def get_entity(self, target):
        if target == "@someone":
            return t.User(id=1, username="someone")
        return t.Channel(id=42, title="Новый чат", photo=t.ChatPhotoEmpty(), date=NOW, megagroup=True, left=True, username="newchat")

    async def __call__(self, request):
        self.calls.append(type(request).__name__)
        if self.error:
            raise self.error
        if type(request).__name__ == "CheckChatInviteRequest":
            return t.ChatInvite(title="Закрытый", photo=t.PhotoEmpty(id=0), participants_count=5, color=0)
        if type(request).__name__ == "ImportChatInviteRequest":
            return t.Updates(updates=[], users=[], chats=[t.Chat(id=77, title="Закрытый", photo=t.ChatPhotoEmpty(), participants_count=5,
                                                                   date=NOW, version=1)], date=NOW, seq=0)
        return None


def test_join_paths():
    run = lambda c, target: asyncio.run(Collector(c).join(target))  # noqa: E731
    c = JoinClient()
    assert run(c, "@newchat")[0] == "joined" and "JoinChannelRequest" in c.calls
    status, chat, _ = run(JoinClient(), "+AbCdEf123456")
    assert status == "joined" and chat.id == 77
    assert run(JoinClient(), "@someone")[0] == "failed"
    assert run(JoinClient(tg_errors.InviteRequestSentError(None)), "+AbCdEf123456")[0] == "requested"
    col = Collector(JoinClient(tg_errors.FloodWaitError(None, capture=600)))
    assert asyncio.run(col.join("@newchat"))[0] == "approved" and col.join_resume_at > datetime.now()


def test_city():
    assert tagging.city_for("Встреча партнёров в Алматы в субботу") == "Almaty"
    assert tagging.city_for("Офис в г. Семей, ул. Абая") == "Semey"
    assert tagging.city_for("Скидки для семей с детьми") is None  # «семей» — не город
    assert tagging.city_for("Звоните", ["+7 7172 55 66 77"]) == "Astana"
    assert tagging.city_for("Қарағандыда кездесу") == "Karaganda"
