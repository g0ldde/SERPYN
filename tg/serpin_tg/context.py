"""Контекст для AI — собирается скриптом: профиль чата (уровень 0) и цепочка «ответ на» (уровень 1). Плюс ссылки t.me."""
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from serpin_tg.models import Channel, Identifier, IdentifierOccurrence, Membership, Message, Person

PINNED_CHARS, DESC_CHARS, REPLY_CHARS = 700, 400, 300


def message_link(c: Channel, tg_message_id: int | None) -> str | None:
    """Публичные: t.me/<имя>/<id>. Закрытые каналы и супергруппы: t.me/c/<id>/<id> — открывается у участника.
    У маленьких обычных групп Telegram ссылок на сообщения не даёт."""
    if not tg_message_id:
        return None
    if c.username:
        return f"https://t.me/{c.username}/{tg_message_id}"
    if c.tg_id and c.type in ("channel", "supergroup"):
        return f"https://t.me/c/{c.tg_id}/{tg_message_id}"
    return None


def person_label(p: Person | None) -> str:
    if p is None:
        return "канал"
    return ("@" + p.username) if p.username else (" ".join(x for x in (p.first_name, p.last_name) if x) or f"id{p.tg_user_id}")


def chat_profile(db: Session, channel_id: int) -> dict:
    c = db.get(Channel, channel_id)
    first, last, total = db.execute(select(func.min(Message.date), func.max(Message.date), func.count()).where(Message.channel_id == channel_id)).one()
    pinned = None
    if c.pinned_msg_id:
        pinned = db.scalar(select(Message.text).where(Message.channel_id == channel_id, Message.tg_message_id == c.pinned_msg_id))
    admins = [person_label(p) for p in db.scalars(select(Person).join(Membership, Membership.person_id == Person.id)
                                                 .where(Membership.channel_id == channel_id, Membership.role.in_(("admin", "creator"))).limit(8))]
    authors = db.execute(select(Message.sender_person_id, func.count()).where(Message.channel_id == channel_id, Message.sender_person_id.is_not(None))
                         .group_by(Message.sender_person_id).order_by(func.count().desc()).limit(5)).all()
    idents = Counter(v for (v,) in db.execute(
        select(Identifier.value_normalized).join(IdentifierOccurrence, IdentifierOccurrence.identifier_id == Identifier.id)
        .where(IdentifierOccurrence.channel_id == channel_id,
               Identifier.kind.in_(("domain", "bot", "tg_username", "referral_link", "referral_code", "wallet")))))
    words = Counter()
    for (kw,) in db.execute(select(Message.matched_keywords).where(Message.channel_id == channel_id, Message.matched_keywords.is_not(None))):
        words.update(kw or [])
    days = max(1, (last - first).days + 1) if first and last else 1
    return {"chat": c.title, "type": c.type, "username": c.username, "participants": c.participants_count,
            "description": (c.description or "")[:DESC_CHARS] or None, "pinned": (pinned or "")[:PINNED_CHARS] or None, "admins": admins,
            "top_authors": [f"{person_label(db.get(Person, pid))} ({n})" for pid, n in authors],
            "frequent_links": [k for k, _ in idents.most_common(8)], "dictionary_terms": [k for k, _ in words.most_common(8)],
            "activity": f"{total} сообщений за {days} дн." if total else None}


LABELS = {"chat": "Чат", "type": "Тип", "username": "Адрес", "participants": "Участников", "description": "Описание", "pinned": "Закреп",
          "admins": "Админы", "top_authors": "Активные авторы", "frequent_links": "Частые ссылки и боты", "dictionary_terms": "Частые слова словаря",
          "activity": "Активность"}


def profile_text(profile: dict) -> str:
    return "\n".join(f"{label}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for key, label in LABELS.items() if (v := profile.get(key)))


def reply_chain(db: Session, x: Message, depth: int = 3) -> list[dict]:
    """Сообщения, на которые отвечает x, от самого раннего к ближайшему."""
    chain, cur, seen = [], x, {x.id}
    while cur.reply_to_msg_id and len(chain) < depth:
        parent = db.scalars(select(Message).where(Message.channel_id == x.channel_id, Message.tg_message_id == cur.reply_to_msg_id)).first()
        if parent is None or parent.id in seen:
            break
        seen.add(parent.id)
        media = (parent.extra or {}).get("media")
        chain.append({"author": person_label(db.get(Person, parent.sender_person_id) if parent.sender_person_id else None),
                      "text": (parent.text or (f"[{media}]" if media else "") or (parent.service_action or ""))[:REPLY_CHARS]})
        cur = parent
    return list(reversed(chain))


def message_item(db: Session, x: Message) -> dict:
    item = {"id": x.id, "chat_id": x.channel_id, "author": person_label(db.get(Person, x.sender_person_id) if x.sender_person_id else None),
            "text": x.text}
    media = (x.extra or {}).get("media")
    if media:
        item["attachment"] = media  # «Новый вывод» с фото — как правило, скриншот выплаты
    chain = reply_chain(db, x)
    if chain:
        item["reply_to"] = chain
    return item
