"""Таблицы сбора Telegram. Имена таблиц и полей совпадают с моделью данных СЕРПІН — сайт подключится к ним напрямую.

id Telegram хранятся в BigInteger: они больше 2^31 (важно для будущего сервера PostgreSQL).
"""
from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from serpin_tg.db import Base


def now() -> datetime:
    return datetime.utcnow()


class Channel(Base):
    __tablename__ = "channels"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(20), default="telegram")
    tg_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(String(255), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(20))  # channel|supergroup|group|private
    participants_count: Mapped[int | None] = mapped_column(Integer)
    pinned_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    url: Mapped[str | None] = mapped_column(String(500))
    extra: Mapped[dict | None] = mapped_column(JSON)  # дата создания, обсуждение, флаги scam/fake/verified, онлайн, медленный режим…
    city: Mapped[str | None] = mapped_column(String(40), index=True)  # город (tagging.CITIES): по описанию и сообщениям
    last_parsed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Person(Base):
    __tablename__ = "persons"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(String(255), index=True)
    first_name: Mapped[str | None] = mapped_column(String(255))
    last_name: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(50))
    bio: Mapped[str | None] = mapped_column(Text)
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False)
    extra: Mapped[dict | None] = mapped_column(JSON)  # флаги Telegram: scam, fake, verified, premium, deleted, язык
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=now)


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="member")  # member|admin|creator
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    messages_count: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("channel_id", "person_id"),)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"))
    tg_message_id: Mapped[int] = mapped_column(BigInteger)
    sender_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"), index=True)
    date: Mapped[datetime] = mapped_column(DateTime, index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    views: Mapped[int | None] = mapped_column(Integer)
    forwards: Mapped[int | None] = mapped_column(Integer)
    fwd_from: Mapped[str | None] = mapped_column(String(255))
    links: Mapped[list | None] = mapped_column(JSON)
    buttons: Mapped[list | None] = mapped_column(JSON)
    service_action: Mapped[str | None] = mapped_column(String(100))
    service_target: Mapped[str | None] = mapped_column(Text)
    post_author: Mapped[str | None] = mapped_column(String(255))
    reply_to_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    extra: Mapped[dict | None] = mapped_column(JSON)  # media, reactions, replies, fwd_*, mention_ids, edit_date…
    matched_keywords: Mapped[list | None] = mapped_column(JSON)
    # Обработка: pending → skipped (отсеян фильтром) | queued (ждёт AI) → done
    filter_status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    msg_class: Mapped[str | None] = mapped_column(String(30), index=True)
    class_confidence: Mapped[float | None] = mapped_column(Float)
    ai_signs: Mapped[dict | None] = mapped_column(JSON)  # {"S1": "дословная цитата"}
    category: Mapped[str | None] = mapped_column(String(30), index=True)  # код из справочника categories (PYRAMID, CRYPTO_PYRAMID…)
    tags: Mapped[list | None] = mapped_column(JSON)  # имена из справочника tags (passive_income, first_line…)
    city: Mapped[str | None] = mapped_column(String(40), index=True)  # город, упомянутый в тексте или по коду телефона
    ai_engine: Mapped[str | None] = mapped_column(String(60))
    ai_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (UniqueConstraint("channel_id", "tg_message_id"), Index("ix_messages_channel_date", "channel_id", "date"))


class ChannelSnapshot(Base):
    """Число участников и онлайн при каждом проходе — динамика роста."""
    __tablename__ = "channel_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id"), index=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    participants_count: Mapped[int | None] = mapped_column(Integer)
    online_count: Mapped[int | None] = mapped_column(Integer)
    messages_total: Mapped[int | None] = mapped_column(Integer)  # id последнего сообщения в чате


class Identifier(Base):
    __tablename__ = "identifiers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    value_normalized: Mapped[str] = mapped_column(String(500))
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    __table_args__ = (UniqueConstraint("kind", "value_normalized"),)


class IdentifierOccurrence(Base):
    __tablename__ = "identifier_occurrences"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    identifier_id: Mapped[int] = mapped_column(ForeignKey("identifiers.id"), index=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"), index=True)
    channel_id: Mapped[int | None] = mapped_column(ForeignKey("channels.id"), index=True)


class JoinQueue(Base):
    """Найденные ссылки на другие каналы. Аккаунт сам никуда не вступает — это список для оператора."""
    __tablename__ = "join_queue"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target: Mapped[str] = mapped_column(String(255), unique=True)
    reason: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="found")
    source_channel_id: Mapped[int | None] = mapped_column(ForeignKey("channels.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class SyncState(Base):
    """Служебная локальная таблица: когда последний раз отправляли данные на сервер. На сервер не отправляется."""
    __tablename__ = "sync_state"
    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str | None] = mapped_column(String(100))


class Keyword(Base):
    __tablename__ = "keywords"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term: Mapped[str] = mapped_column(String(255))
    lang: Mapped[str] = mapped_column(String(10), default="ru")
    sign_code: Mapped[str] = mapped_column(String(5))
    weight: Mapped[int] = mapped_column(Integer, default=3)
    is_regex: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="active")
    hits_count: Mapped[int] = mapped_column(Integer, default=0)
    last_hit_at: Mapped[datetime | None] = mapped_column(DateTime)
