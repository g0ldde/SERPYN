"""Раннее предупреждение, снимки сайтов, отбор медиа — без сети."""
from datetime import datetime, timedelta

from serpin_tg import alerts, media, sites
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, ChannelSnapshot, Identifier, IdentifierOccurrence, JoinQueue, Message

NOW = datetime.now()


def _msg(db, cid, n, cls, signs=None, extra=None, hours=1):
    m = Message(channel_id=cid, tg_message_id=n, date=NOW - timedelta(hours=hours), text=f"текст {n}", msg_class=cls,
                class_confidence=0.9, ai_signs=signs, filter_status="done", extra=extra)
    db.add(m)
    db.flush()
    return m


def test_alert_rules(fresh):
    with session_scope() as db:
        a = Channel(tg_id=1, username="alpha", title="Альфа", type="supergroup")
        b = Channel(tg_id=2, title="Бета", type="channel")
        db.add_all([a, b])
        db.flush()
        _msg(db, a.id, 1, "invest_call", {"S1": "гарантируем 30%", "S6": "пассивный доход"})
        _msg(db, a.id, 2, "recruit_call", {"S3": "бонус за друга"})
        for i in range(3, 8):
            _msg(db, a.id, i, "invest_call")
        _msg(db, a.id, 8, "victim_complaint")
        _msg(db, a.id, 9, "victim_complaint")
        w = Identifier(kind="wallet", value_normalized="TXabc")
        db.add(w)
        db.flush()
        db.add_all([IdentifierOccurrence(identifier_id=w.id, channel_id=a.id), IdentifierOccurrence(identifier_id=w.id, channel_id=b.id)])
        db.add_all([ChannelSnapshot(channel_id=b.id, captured_at=NOW - timedelta(days=5), participants_count=100),
                    ChannelSnapshot(channel_id=b.id, captured_at=NOW, participants_count=150)])
        db.add_all([JoinQueue(target=f"@chat{i}", source_channel_id=a.id, status="found") for i in range(3)])
        db.flush()
        out = {x["key"].split(":")[0]: x for x in alerts.local_rules(db, NOW)}
    assert out["pyramid"]["severity"] == "critical" and "S1, S3, S6" in out["pyramid"]["body"]
    assert out["pyramid"]["evidence"][0]["url"].startswith("https://t.me/alpha/")
    assert out["burst"]["severity"] == "high"
    assert out["victims"]["title"].endswith("(2)")
    assert out["shared"]["target_type"] == "identifier"
    assert "+50%" in out["growth"]["body"]
    assert out["newgroups"]["severity"] == "info"
    assert alerts.save(list(out.values())) == 0  # без сервера ничего не пишется и не падает


def test_site_text_and_diff():
    title, body = sites.page_text("<html><head><title> Altyn  Profit </title><style>x{}</style></head>"
                                  "<body><script>alert(1)</script><h1>Доход 30%</h1><p>в месяц</p></body></html>")
    assert title == "Altyn Profit" and body == "Доход 30%\nв месяц"
    assert sites.host_of("https://www.Altyn-Profit.example/ref?x=1") == "altyn-profit.example"
    assert sites.host_of("t.me/somechat") is None and sites.host_of("10.0.0.1") is None
    d = sites.diff_summary("Доход 30%\nв месяц", "Доход 50%\nв месяц")
    assert d.startswith("добавлено строк: 1, удалено: 1") and "+ Доход 50%" in d
    assert sites._public("localhost") is False


def test_media_pending(fresh):
    with session_scope() as db:
        c = Channel(tg_id=10, title="Гамма", type="channel")
        db.add(c)
        db.flush()
        _msg(db, c.id, 1, "invest_call", extra={"media": "photo"})
        _msg(db, c.id, 2, "neutral", extra={"media": "photo"})
        _msg(db, c.id, 3, "invest_call", extra={"media": "sticker"})
        m4 = _msg(db, c.id, 4, "invest_call", extra={"media": "video"})
        media.mark(db, m4.id, {"skip": "больше 20 МБ"})
        rows = media.pending(db, 10)
        assert [r[3] for r in rows] == [1]
        assert media.summary(db) == {"saved": 0, "skipped": 1}


def test_common_services_are_not_links(fresh):
    """Zoom или YouTube в двух чатах — не связь; общий кошелёк и свой домен проекта — связь."""
    with session_scope() as db:
        a, b = Channel(tg_id=11, title="Один", type="group"), Channel(tg_id=12, title="Два", type="group")
        db.add_all([a, b])
        db.flush()
        _msg(db, a.id, 1, "invest_call", {"S1": "30% в месяц", "S3": "бонус за друга", "S6": "пассивный доход"})
        ids = [Identifier(kind=k, value_normalized=v) for k, v in (("domain", "us06web.zoom.us"), ("domain", "youtu.be"),
                                                                    ("domain", "altyn-kapital.example"), ("wallet", "0xabc"))]
        db.add_all(ids)
        db.flush()
        db.add_all(IdentifierOccurrence(identifier_id=i.id, channel_id=c.id) for i in ids for c in (a, b))
        db.flush()
        body = " ".join(x["body"] for x in alerts.local_rules(db, NOW) if x["type"] == "shared_identifier")
    assert "altyn-kapital.example" in body and "0xabc" in body and "zoom" not in body and "youtu" not in body
