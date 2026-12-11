"""Запись собранного в БД пачками. Один Store живёт одну транзакцию (пачку сообщений): кеши снимают лишние запросы."""
from collections import Counter
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from serpin_tg.detector import detect
from serpin_tg import tagging
from serpin_tg.extract import extract
from serpin_tg.models import Channel, ChannelSnapshot, Identifier, IdentifierOccurrence, JoinQueue, Keyword, Membership, Message, Person

ROLE_RANK = {"member": 0, "admin": 1, "creator": 2}


def last_message_id(db: Session, channel_id: int) -> int:
    """Граница для дозагрузки: дальше берутся только сообщения новее неё.
    Закреп не учитывается: он может быть старым и единственным сохранённым — тогда граница уехала бы в прошлое."""
    pinned = db.scalar(select(Channel.pinned_msg_id).where(Channel.id == channel_id))
    q = select(func.max(Message.tg_message_id)).where(Message.channel_id == channel_id)
    if pinned:
        q = q.where(Message.tg_message_id != pinned)
    return db.scalar(q) or 0


def link_sources(fields: dict) -> list[dict]:
    """Всё, где может быть ссылка или телефон помимо текста: кнопки, скрытые ссылки, превью, присланный контакт."""
    extra = fields.get("extra") or {}
    out = list(fields.get("buttons") or [])
    out += [{"url": u} for u in extra.get("hidden_urls", [])]
    if extra.get("contact", {}).get("phone"):
        out.append({"url": "+" + extra["contact"]["phone"].lstrip("+")})
    return out


class Store:
    def __init__(self, db: Session, keywords: list[dict]):
        self.db, self.keywords = db, keywords
        self.persons: dict[int, int] = {}
        self.idents: dict[tuple[str, str], int] = {}
        self.existing: dict[int, set[int]] = {}
        self.member_msgs: Counter = Counter()
        self.kw_hits: Counter = Counter()
        self.archive: list[dict] = []
        self.saved = 0

    # ── Каналы и люди ──────────────────────────────────────────────────────
    def channel(self, *, tg_id: int, username: str | None, title: str, type: str, description: str | None = None,
                participants: int | None = None, pinned_msg_id: int | None = None, extra: dict | None = None) -> Channel:
        c = self.db.scalars(select(Channel).where(Channel.tg_id == tg_id)).first()
        if c is None:
            c = Channel(tg_id=tg_id, title=title, type=type)
            self.db.add(c)
        c.username, c.title, c.type = username or c.username, title or c.title, type
        c.url = f"https://t.me/{c.username}" if c.username else c.url
        if description is not None:
            c.description = description
        if participants is not None:
            c.participants_count = participants
        if pinned_msg_id is not None:
            c.pinned_msg_id = pinned_msg_id
        if extra:
            c.extra = {**(c.extra or {}), **extra}
        c.last_parsed_at = datetime.utcnow()
        self.db.flush()
        return c

    def person(self, *, tg_user_id: int, username=None, first_name=None, last_name=None, phone=None, is_bot=False, bio=None, extra=None) -> int:
        if tg_user_id in self.persons and bio is None and not extra:
            return self.persons[tg_user_id]
        p = self.db.scalars(select(Person).where(Person.tg_user_id == tg_user_id)).first()
        if p is None:
            p = Person(tg_user_id=tg_user_id, is_bot=is_bot)
            self.db.add(p)
        p.username = username or p.username
        p.first_name = first_name or p.first_name
        p.last_name = last_name or p.last_name
        p.phone = phone or p.phone
        p.bio = bio or p.bio
        if extra:
            p.extra = {**(p.extra or {}), **extra}
        p.last_seen = datetime.utcnow()
        self.db.flush()
        self.persons[tg_user_id] = p.id
        return p.id

    def member(self, channel_id: int, person_id: int, role: str = "member") -> None:
        ms = self.db.scalars(select(Membership).where(Membership.channel_id == channel_id, Membership.person_id == person_id)).first()
        if ms is None:
            self.db.add(Membership(channel_id=channel_id, person_id=person_id, role=role))
        elif ROLE_RANK.get(role, 0) > ROLE_RANK.get(ms.role, 0):
            ms.role = role
        if ms is not None:
            ms.last_seen = datetime.utcnow()

    # ── Сообщения ──────────────────────────────────────────────────────────
    def known(self, channel_id: int, tg_message_id: int) -> bool:
        if channel_id not in self.existing:
            self.existing[channel_id] = set(self.db.scalars(select(Message.tg_message_id).where(Message.channel_id == channel_id)))
        return tg_message_id in self.existing[channel_id]

    def message(self, channel: Channel, *, tg_message_id: int, date: datetime, text: str = "", sender_id: int | None = None,
                archive: dict | None = None, **fields) -> Message | None:
        """Сохраняет сообщение один раз. Реквизиты, совпадения словаря и найденные ссылки — сразу."""
        if self.known(channel.id, tg_message_id):
            return None
        service = fields.get("service_action")
        found = extract(text, link_sources(fields)) if (text or link_sources(fields)) and not service else None
        hit = detect(text, self.keywords) if text and not service else {"matched": [], "ids": []}
        phones = [v for k, v in found.identifiers if k == "phone"] if found else []
        city = tagging.city_for(text, phones) if text and not service else None
        x = Message(channel_id=channel.id, tg_message_id=tg_message_id, sender_person_id=sender_id, date=date, text=text or "", city=city,
                    links=[v for k, v in found.identifiers if k in ("url", "referral_link")] if found else None,
                    matched_keywords=hit["matched"] or None, filter_status="pending" if text and not service else "skipped", **fields)
        self.db.add(x)
        self.db.flush()
        self.existing[channel.id].add(tg_message_id)
        if found:
            self._identifiers(found, channel, x.id)
        self.kw_hits.update(hit["ids"])
        if sender_id:
            self.member_msgs[(channel.id, sender_id)] += 1
        if archive is not None:
            self.archive.append(archive)
        self.saved += 1
        return x

    def _identifiers(self, found, channel: Channel, message_id: int) -> None:
        for kind, value in found.identifiers:
            key = (kind, value)
            if key not in self.idents:
                row = self.db.scalars(select(Identifier).where(Identifier.kind == kind, Identifier.value_normalized == value)).first()
                if row is None:
                    row = Identifier(kind=kind, value_normalized=value)
                    self.db.add(row)
                    self.db.flush()
                self.idents[key] = row.id
            self.db.add(IdentifierOccurrence(identifier_id=self.idents[key], message_id=message_id, channel_id=channel.id))
        for target in found.targets:
            if target.lstrip("@").lower() == (channel.username or "").lower():
                continue
            t = target if target.startswith("+") else "@" + target.lstrip("@").lower()
            if not self.db.scalar(select(JoinQueue.id).where(JoinQueue.target == t)):
                known = not t.startswith("+") and self.db.scalar(select(Channel.id).where(func.lower(Channel.username) == t[1:]))
                if not known:
                    self.db.add(JoinQueue(target=t, reason=f"Ссылка в «{channel.title}»", source_channel_id=channel.id))
                    self.db.flush()

    def channel_city(self, channel_id: int) -> str | None:
        """Город чата: из названия и описания, иначе самый частый среди сообщений (от 2 упоминаний). Ручная правка — на сайте."""
        c = self.db.get(Channel, channel_id)
        city = tagging.city_for(f"{c.title or ''} {c.description or ''}")
        if not city:
            top = self.db.execute(select(Message.city, func.count()).where(Message.channel_id == channel_id, Message.city.is_not(None))
                                  .group_by(Message.city).order_by(func.count().desc()).limit(1)).first()
            city = top[0] if top and top[1] >= 2 else None
        c.city = city
        return city

    def snapshot(self, channel_id: int, participants: int | None, online: int | None, last_id: int | None) -> None:
        self.db.add(ChannelSnapshot(channel_id=channel_id, participants_count=participants, online_count=online, messages_total=last_id))

    def edit(self, channel_id: int, tg_message_id: int, text: str, extra: dict | None, edit_date: str | None) -> bool:
        """Правка сообщения: новый текст уходит на повторную проверку, прежний сохраняется в extra.edits."""
        x = self.db.scalars(select(Message).where(Message.channel_id == channel_id, Message.tg_message_id == tg_message_id)).first()
        if x is None:
            return False
        ex = dict(x.extra or {})
        if (text or "") != (x.text or ""):
            ex["edits"] = (ex.get("edits") or [])[-4:] + [{"text": x.text, "until": edit_date}]
            x.text = text or ""
            x.filter_status, x.msg_class, x.class_confidence, x.ai_signs, x.category, x.tags = "pending", None, None, None, None, None
            found = extract(x.text, link_sources({"buttons": x.buttons, "extra": extra}))
            x.city = tagging.city_for(x.text, [v for k, v in found.identifiers if k == "phone"])
            if found.identifiers:
                ch = self.db.get(Channel, channel_id)
                self._identifiers(found, ch, x.id)
        ex.update({k: v for k, v in (extra or {}).items() if k != "edits"})
        x.extra = ex
        return True

    def mark_deleted(self, channel_id: int | None, tg_ids: list[int]) -> int:
        """Удалённые в Telegram сообщения не стираются из базы — помечаются (это тоже доказательство)."""
        q = select(Message).where(Message.tg_message_id.in_(tg_ids))
        if channel_id:
            q = q.where(Message.channel_id == channel_id)
        else:  # Telegram не сообщает чат только для обычных групп: там id сообщений общие для аккаунта
            q = q.join(Channel, Channel.id == Message.channel_id).where(Channel.type == "group")
        n = 0
        for x in self.db.scalars(q):
            x.extra = {**(x.extra or {}), "deleted_at": datetime.utcnow().isoformat(timespec="seconds")}
            n += 1
        return n

    def finish(self) -> None:
        """Счётчики сообщений участников и попаданий словаря — одной порцией в конце пачки."""
        for (cid, pid), n in self.member_msgs.items():
            self.member(cid, pid)
            self.db.flush()
            self.db.execute(update(Membership).where(Membership.channel_id == cid, Membership.person_id == pid)
                            .values(messages_count=Membership.messages_count + n))
        for kid, n in self.kw_hits.items():
            self.db.execute(update(Keyword).where(Keyword.id == kid).values(hits_count=Keyword.hits_count + n, last_hit_at=datetime.utcnow()))
        self.member_msgs.clear()
        self.kw_hits.clear()
