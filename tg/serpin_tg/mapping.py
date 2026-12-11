"""Перевод объектов Telethon в поля БД. Без сети, поэтому проверяется тестами на настоящих типах Telethon."""
from telethon.tl import types as t


def dialog_type(entity) -> str | None:
    if isinstance(entity, t.Channel):
        return "supergroup" if (entity.megagroup or entity.gigagroup) else "channel"
    if isinstance(entity, (t.Chat, t.ChatForbidden, t.ChannelForbidden)):
        return "group"
    if isinstance(entity, t.User):
        return None if entity.bot else "private"
    return None


def entity_title(entity) -> str:
    if isinstance(entity, t.User):
        return " ".join(x for x in (entity.first_name, entity.last_name) if x) or "Личный чат"
    return getattr(entity, "title", None) or "Без названия"


USER_FLAGS = ("scam", "fake", "verified", "premium", "deleted", "restricted", "support", "bot_business")
CHANNEL_FLAGS = ("scam", "fake", "verified", "restricted", "signatures", "has_link", "has_geo", "slowmode_enabled", "noforwards",
                 "join_request", "join_to_send", "forum", "gigagroup")


def person_fields(user: t.User) -> dict:
    extra = {f: True for f in USER_FLAGS if getattr(user, f, False)}
    if getattr(user, "lang_code", None):
        extra["lang"] = user.lang_code
    usernames = [u.username for u in (getattr(user, "usernames", None) or []) if getattr(u, "username", None)]
    if usernames:
        extra["usernames"] = usernames  # дополнительные (коллекционные) имена
    if getattr(user, "emoji_status", None) is not None:
        extra["emoji_status"] = True
    return dict(tg_user_id=user.id, username=user.username or (usernames[0] if usernames else None), first_name=user.first_name,
                last_name=user.last_name, phone=user.phone, is_bot=bool(user.bot), extra=extra or None)


def channel_extra(entity, full=None) -> dict:
    """Сведения о чате: флаги Telegram, дата создания, связанное обсуждение, счётчики из полной информации."""
    out = {f: True for f in CHANNEL_FLAGS if getattr(entity, f, False)}
    if getattr(entity, "date", None):
        out["created"] = entity.date.isoformat()
    usernames = [u.username for u in (getattr(entity, "usernames", None) or []) if getattr(u, "username", None)]
    if usernames:
        out["usernames"] = usernames
    if full is not None:
        for name in ("linked_chat_id", "online_count", "admins_count", "kicked_count", "banned_count", "slowmode_seconds",
                     "migrated_from_chat_id", "location"):
            v = getattr(full, name, None)
            if v:
                out[name] = v if isinstance(v, (int, str)) else str(v)
        invite = getattr(full, "exported_invite", None)
        if getattr(invite, "link", None):
            out["invite_link"] = invite.link
    return out


def participant_role(participant) -> str:
    if isinstance(participant, (t.ChannelParticipantCreator, t.ChatParticipantCreator)):
        return "creator"
    if isinstance(participant, (t.ChannelParticipantAdmin, t.ChatParticipantAdmin)):
        return "admin"
    return "member"


def button_list(message) -> list[dict]:
    """Ссылки инлайн-кнопок: в них часто прячут адреса каналов."""
    markup = getattr(message, "reply_markup", None)
    if not isinstance(markup, t.ReplyInlineMarkup):
        return []
    return [{"text": b.text, "url": b.url} for row in markup.rows for b in row.buttons if isinstance(b, (t.KeyboardButtonUrl, t.KeyboardButtonUrlAuth))]


def service_info(action) -> tuple[str, list[int]] | None:
    """Название служебного действия и id участников, на которых оно направлено."""
    if isinstance(action, t.MessageActionChatAddUser):
        return "добавил участника", list(action.users)
    if isinstance(action, t.MessageActionChatJoinedByLink):
        return "вступил по ссылке", []
    if isinstance(action, t.MessageActionChatJoinedByRequest):
        return "вступил по заявке", []
    if isinstance(action, t.MessageActionPinMessage):
        return "закрепил сообщение", []
    if isinstance(action, t.MessageActionChatDeleteUser):
        return "удалил участника", [action.user_id]
    if isinstance(action, (t.MessageActionChannelCreate, t.MessageActionChatCreate)):
        return "создал чат", []
    return None


def media_kind(media) -> str | None:
    if media is None:
        return None
    if isinstance(media, t.MessageMediaPhoto):
        return "photo"
    if isinstance(media, t.MessageMediaDocument):
        attrs = getattr(getattr(media, "document", None), "attributes", None) or []
        if any(isinstance(a, t.DocumentAttributeSticker) for a in attrs):
            return "sticker"
        if any(isinstance(a, t.DocumentAttributeAudio) and a.voice for a in attrs):
            return "voice"
        video = [a for a in attrs if isinstance(a, t.DocumentAttributeVideo)]
        if video:
            return "video_note" if video[0].round_message else "video"
        return "document"
    return {t.MessageMediaWebPage: "webpage", t.MessageMediaPoll: "poll", t.MessageMediaGeo: "geo",
            t.MessageMediaContact: "contact"}.get(type(media), "other")


def hidden_urls(message) -> list[str]:
    """Ссылки, которых нет в тексте: под словом (MessageEntityTextUrl) и в превью страницы. В них часто прячут адреса."""
    out = [e.url for e in (getattr(message, "entities", None) or []) if isinstance(e, t.MessageEntityTextUrl) and e.url]
    page = getattr(getattr(message, "media", None), "webpage", None)
    if isinstance(page, t.WebPage) and page.url:
        out.append(page.url)
    return list(dict.fromkeys(out))


def media_details(media) -> dict:
    """Содержимое вложения без скачивания: превью ссылки, опрос, контакт, место, имя и размер файла."""
    if media is None:
        return {}
    if isinstance(media, t.MessageMediaWebPage) and isinstance(media.webpage, t.WebPage):
        w = media.webpage
        return {"webpage": {k: v for k, v in (("url", w.url), ("site", w.site_name), ("title", w.title),
                                               ("description", (w.description or "")[:500] or None)) if v}}
    if isinstance(media, t.MessageMediaPoll):
        q = media.poll.question
        q = getattr(q, "text", q)
        answers = [getattr(a.text, "text", a.text) for a in media.poll.answers]
        total = getattr(media.results, "total_voters", None)
        return {"poll": {"question": q, "answers": answers, "voters": total}}
    if isinstance(media, t.MessageMediaContact):
        return {"contact": {k: v for k, v in (("phone", media.phone_number), ("name", " ".join(x for x in (media.first_name, media.last_name) if x)),
                                               ("user_id", media.user_id or None)) if v}}
    if isinstance(media, (t.MessageMediaGeo, t.MessageMediaVenue, t.MessageMediaGeoLive)):
        g = media.geo
        out = {"geo": {"lat": getattr(g, "lat", None), "long": getattr(g, "long", None)}}
        if isinstance(media, t.MessageMediaVenue):
            out["geo"].update(title=media.title, address=media.address)
        return out
    doc = getattr(media, "document", None)
    if isinstance(media, t.MessageMediaDocument) and isinstance(doc, t.Document):
        info = {"mime": doc.mime_type, "size": doc.size}
        for a in doc.attributes:
            if isinstance(a, t.DocumentAttributeFilename):
                info["file_name"] = a.file_name
            elif isinstance(a, (t.DocumentAttributeVideo, t.DocumentAttributeAudio)):
                info["duration"] = int(a.duration or 0)
                if getattr(a, "title", None):
                    info["title"] = a.title
        return {"file": info}
    if isinstance(media, t.MessageMediaPhoto) and getattr(media, "photo", None) is not None:
        return {"photo_id": media.photo.id}
    return {}


def reply_to_id(message) -> int | None:
    """id сообщения в этом же чате, на которое дан ответ. Ответы на сообщения других чатов не учитываются."""
    r = getattr(message, "reply_to", None)
    if isinstance(r, t.MessageReplyHeader) and r.reply_to_msg_id and r.reply_to_peer_id is None:
        return r.reply_to_msg_id
    return None


def message_extra(message) -> dict:
    """Метаданные для аналитики активности и контекста: медиа, реакции, ответы, пересылки, упоминания."""
    out: dict = {}
    kind = media_kind(getattr(message, "media", None))
    if kind:
        out["media"] = kind
    reactions = getattr(message, "reactions", None)
    if reactions is not None and getattr(reactions, "results", None):
        by: dict[str, int] = {}
        for rc in reactions.results:
            key = getattr(rc.reaction, "emoticon", None) or type(rc.reaction).__name__
            by[key] = by.get(key, 0) + rc.count
        out["reactions"], out["reactions_by"] = sum(by.values()), by
    replies = getattr(message, "replies", None)
    if replies is not None and getattr(replies, "replies", None):
        out["replies"] = replies.replies
    r = getattr(message, "reply_to", None)
    if isinstance(r, t.MessageReplyHeader) and r.reply_to_top_id:
        out["topic_id"] = r.reply_to_top_id
    if getattr(message, "edit_date", None):
        out["edit_date"] = message.edit_date.isoformat()
    for name in ("grouped_id", "via_bot_id"):
        if getattr(message, name, None):
            out[name] = getattr(message, name)
    if getattr(message, "pinned", False):
        out["pinned"] = True
    fwd = getattr(message, "fwd_from", None)
    if fwd is not None:
        if isinstance(fwd.from_id, t.PeerUser):
            out["fwd_user_id"] = fwd.from_id.user_id
        elif isinstance(fwd.from_id, t.PeerChannel):
            out["fwd_channel_id"] = fwd.from_id.channel_id
        if fwd.channel_post:
            out["fwd_msg_id"] = fwd.channel_post
        if fwd.date:
            out["fwd_date"] = fwd.date.isoformat()
    out.update(media_details(getattr(message, "media", None)))
    hidden = hidden_urls(message)
    if hidden:
        out["hidden_urls"] = hidden
    for name in ("noforwards", "silent", "from_scheduled", "post"):
        if getattr(message, name, False):
            out[name] = True
    if getattr(message, "ttl_period", None):
        out["ttl_period"] = message.ttl_period  # сообщение самоудаляется
    if getattr(message, "via_business_bot_id", None):
        out["via_business_bot_id"] = message.via_business_bot_id
    fwd0 = getattr(message, "fwd_from", None)
    if fwd0 is not None and (fwd0.from_name or getattr(fwd0, "post_author", None)):
        out["fwd_name"] = fwd0.from_name or fwd0.post_author
    mentions = [e.user_id for e in (getattr(message, "entities", None) or []) if isinstance(e, t.MessageEntityMentionName)]
    if mentions:
        out["mention_ids"] = mentions
    return out
