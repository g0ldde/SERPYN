"""Очередь на анализ AI: Telegram первым, но WhatsApp получает свою долю каждого пакета."""
from datetime import datetime, timedelta

from serpin_tg import ai
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, Message


def _fill(db, tg_n, wa_n):
    tg = Channel(tg_id=1, title="TG", type="supergroup")
    wa = Channel(tg_id=-1, title="WA", type="group", platform="whatsapp")
    db.add_all([tg, wa])
    db.flush()
    now = datetime.utcnow()
    for i in range(tg_n):
        db.add(Message(channel_id=tg.id, tg_message_id=i + 1, date=now - timedelta(minutes=i), text="t", filter_status="queued"))
    for i in range(wa_n):
        db.add(Message(channel_id=wa.id, tg_message_id=i + 1, date=now - timedelta(minutes=i), text="w", filter_status="queued"))
    db.flush()
    return tg.id, wa.id


def test_telegram_first_with_whatsapp_share(fresh):
    with session_scope() as db:
        tg, wa = _fill(db, 200, 50)
        batch = ai.queued(db, 100)
        chans = [m.channel_id for m in batch]
        assert len(batch) == 100 and chans.count(wa) == 25 and chans[:75] == [tg] * 75  # Telegram первым, четверть — WhatsApp
        assert batch[0].date >= batch[1].date  # новые первыми
        assert len(ai.queued(db)) == 250


def test_unused_share_goes_to_other_platform(fresh):
    with session_scope() as db:
        tg, wa = _fill(db, 200, 5)
        assert [m.channel_id for m in ai.queued(db, 100)].count(wa) == 5  # WhatsApp меньше доли — место отдаётся Telegram
    with session_scope() as db:
        db.query(Message).delete()
        db.query(Channel).delete()
        db.flush()
        tg, wa = _fill(db, 10, 200)
        assert [m.channel_id for m in ai.queued(db, 100)].count(wa) == 90  # Telegram мало — остальное WhatsApp
