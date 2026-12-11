"""Сборщик WhatsApp (папка whatsapp; общие таблицы, фильтр, AI и риск — из ../tg/serpin_tg): вход по QR как «связанное устройство», не больше 3 выбранных групп, история и новые сообщения.

Как устроено (то же, что WhatsApp Web / Desktop — протокол связанных устройств, библиотека neonize на основе whatsmeow):
- Вход один раз: QR в терминале (и картинкой whatsapp/data/whatsapp_qr.png) → телефон: «Связанные устройства → Привязка устройства».
  Сессия — whatsapp/data/whatsapp.sqlite3: это доступ к аккаунту, файл никому не передавать и не выкладывать.
- Сохраняются ТОЛЬКО выбранные группы (до WA_MAX_CHATS = 3). Остальные чаты аккаунта не пишутся никуда: от них хранится
  лишь название и id последнего сообщения в памяти (нужно, чтобы запросить историю, когда группу выберут).
- Выбор — на сайте (WhatsApp → «Чаты аккаунта», таблица wa_chats на сервере) или командой `wa.py select`.
- История: при первой привязке телефон сам присылает недавнюю переписку — для выбранных групп она сохраняется сразу,
  для остальных держится в памяти WA_BUFFER_MINUTES минут (вдруг группу выберут). Глубже — запросами к телефону
  по WA_HISTORY_PAGE сообщений до WA_HISTORY_DAYS дней назад (телефон должен быть в сети).
- Сообщения ложатся в те же таблицы, что и Telegram (channels.platform = 'whatsapp'): фильтр словаря, очередь AI,
  реквизиты, участники и роли, риск, уведомления и сайт работают без изменений.
- Аккаунт ничего не отправляет и не читает вслух: не ставит «прочитано», не пишет, не вступает в группы.

Разбор сообщений (content, history_record, live_record) — чистые функции без сети: проверяются тестами на подставных объектах.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import queue
import random
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from serpin_tg.db import session_scope
from serpin_tg.models import Channel, Message, SyncState
from serpin_tg.settings import settings
from serpin_wa.settings import ws

log = logging.getLogger("serpin.wa")
PLATFORM = "whatsapp"
GROUP = "g.us"
USER = "s.whatsapp.net"
LID = "lid"


def say(*a) -> None:
    print(*a, flush=True)


# ── Идентификаторы: в общих таблицах id — числа (BigInteger), у WhatsApp — строки ──────────────────────────────────
def _h(s: str, bits: int = 60) -> int:
    return int(hashlib.sha1(s.encode()).hexdigest(), 16) & ((1 << bits) - 1)


def chat_key(jid: str) -> int:
    """channels.tg_id для группы WhatsApp: отрицательный (у Telegram id положительные — не пересекутся)."""
    return -(_h("chat:" + jid) or 1)


def msg_key(wa_id: str) -> int:
    """messages.tg_message_id: уникален внутри чата; исходный id WhatsApp — в extra.wa_id."""
    return _h("msg:" + wa_id) or 1


def split_jid(j) -> tuple[str, str]:
    """JID (объект neonize или строка «7701…@s.whatsapp.net», «7701…:3@…», «1203…@g.us») → (user, server)."""
    if j is None:
        return "", ""
    if isinstance(j, str):
        user, _, server = j.partition("@")
    else:
        user, server = getattr(j, "User", "") or "", getattr(j, "Server", "") or ""
    return user.split(":")[0].split(".")[0], server


def jid_str(j) -> str:
    user, server = split_jid(j)
    return f"{user}@{server}" if user and server else ""


def person_key(user: str, server: str) -> int:
    """persons.tg_user_id: −номер телефона для обычных аккаунтов; для скрытых (LID) — хеш с битом 61 (номера телефонов
    короче 2^50, поэтому не совпадут). Telegram id положительные."""
    if server == USER and user.isdigit():
        return -int(user)
    return -(_h(f"{server}:{user}", 58) | (1 << 61))


def to_dt(ts) -> datetime | None:
    """Время WhatsApp (секунды, иногда миллисекунды) → UTC без зоны, как в остальной базе."""
    try:
        v = float(ts or 0)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    while v > 1e11:  # миллисекунды и мельче
        v /= 1000
    return datetime.fromtimestamp(v, tz=timezone.utc).replace(tzinfo=None)


# ── Разбор содержимого сообщения ────────────────────────────────────────────────────────────────────────────────
def has(o, name: str) -> bool:
    """Задано ли поле. У protobuf пустое вложенное сообщение всё равно возвращается объектом — поэтому HasField."""
    if o is None:
        return False
    hf = getattr(o, "HasField", None)
    if hf is not None:
        try:
            return bool(hf(name))
        except ValueError:  # не сообщение, а скаляр или повторяющееся поле
            v = getattr(o, name, None)
            return bool(v)
    return bool(getattr(o, name, None))


def sv(o, *path) -> str:
    for p in path:
        if o is None:
            return ""
        o = getattr(o, p, None)
    return o.strip() if isinstance(o, str) else ""


def num(o, name):
    v = getattr(o, name, None)
    return v if isinstance(v, (int, float)) and v else None


WRAPPERS = ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2", "viewOnceMessageV2Extension",
            "documentWithCaptionMessage", "editedMessage", "groupMentionedMessage", "lottieStickerMessage")
MEDIA = {"imageMessage": "photo", "videoMessage": "video", "documentMessage": "document", "audioMessage": "audio",
         "stickerMessage": "sticker", "contactMessage": "contact", "contactsArrayMessage": "contact",
         "locationMessage": "geo", "liveLocationMessage": "geo",
         "pollCreationMessage": "poll", "pollCreationMessageV2": "poll", "pollCreationMessageV3": "poll"}
DOWNLOADABLE = ("imageMessage", "videoMessage", "documentMessage")  # фото, видео, файлы — скачиваются, если сообщение с признаками
CONTEXT_FROM = ("extendedTextMessage", "imageMessage", "videoMessage", "documentMessage", "audioMessage", "stickerMessage",
                "contactMessage", "locationMessage", "buttonsMessage", "templateMessage", "listMessage", "interactiveMessage",
                "pollCreationMessage", "pollCreationMessageV3", "groupInviteMessage", "productMessage")
SKIP = ("reactionMessage", "encReactionMessage", "pollUpdateMessage", "keepInChatMessage", "senderKeyDistributionMessage")
PHONE_RE = re.compile(r"(?:waid=(\d{7,15}))|(?:TEL[^:\n]*:\s*(\+?[\d][\d\s()\-]{6,}\d))", re.I)
REVOKE, EDIT = 0, 14  # ProtocolMessage.Type


def unwrap(m):
    """Снять обёртки: исчезающие, «одноразовый просмотр», документ с подписью, правка."""
    for _ in range(6):
        for w in WRAPPERS:
            if has(m, w):
                m = getattr(getattr(m, w), "message", None)
                break
        else:
            return m
    return m


def vcard_phones(vcard: str) -> list[str]:
    out = []
    for waid, tel in PHONE_RE.findall(vcard or ""):
        digits = re.sub(r"\D", "", waid or tel)
        if len(digits) >= 7 and "+" + digits not in out:
            out.append("+" + digits)
    return out


def content(m) -> dict | None:
    """Сообщение WhatsApp (waE2E.Message) → {text, extra, hidden, buttons, fwd_from, reply_to}.
    Удаление — {"revoke": id}, правка — {"edit": id, ...новое содержимое}. None — нечего сохранять (реакции, служебное шифрование)."""
    m = unwrap(m)
    if m is None:
        return None
    if has(m, "protocolMessage"):
        p = m.protocolMessage
        kind, target = getattr(p, "type", None), sv(p, "key", "ID")
        if kind == REVOKE and target:
            return {"revoke": target}
        if kind == EDIT and target and has(p, "editedMessage"):
            inner = content(p.editedMessage)
            if inner and "revoke" not in inner and "edit" not in inner:
                return {"edit": target, **inner}
        return None
    if any(has(m, k) for k in SKIP) and not any(has(m, k) for k in ("conversation", "extendedTextMessage", *MEDIA)):
        return None
    texts: list[str] = []
    hidden: list[str] = []
    buttons: list[dict] = []
    ex: dict = {}

    def add(s: str) -> None:
        s = (s or "").strip()
        if s and s not in texts:
            texts.append(s)

    def url(u: str, label: str | None = None) -> None:
        u = (u or "").strip()
        if u.startswith(("http://", "https://")) and u not in hidden:
            hidden.append(u)
            if label is not None:
                buttons.append({"text": label, "url": u})

    add(sv(m, "conversation"))
    if has(m, "extendedTextMessage"):
        e = m.extendedTextMessage
        add(sv(e, "text"))
        url(sv(e, "matchedText"))
        if sv(e, "title") or sv(e, "description"):
            ex["webpage"] = {k: v for k, v in (("url", sv(e, "matchedText")), ("title", sv(e, "title")),
                                               ("description", sv(e, "description")[:500])) if v}
    for key, kind in MEDIA.items():
        if not has(m, key):
            continue
        sub = getattr(m, key)
        ex["media"] = kind
        add(sv(sub, "caption"))
        info = {k: v for k, v in (("mime", sv(sub, "mimetype")), ("size", num(sub, "fileLength")), ("file_name", sv(sub, "fileName")),
                                  ("duration", num(sub, "seconds"))) if v}
        if kind in ("photo", "video", "document", "audio") and info:
            ex["file"] = info
        if key == "audioMessage" and getattr(sub, "PTT", False):
            ex["media"] = "voice"
        if key == "contactMessage":
            phones = vcard_phones(sv(sub, "vcard"))
            ex["contact"] = {k: v for k, v in (("name", sv(sub, "displayName")), ("phone", phones[0] if phones else None)) if v}
            if len(phones) > 1:
                ex["contact"]["phones"] = phones
        if key == "contactsArrayMessage":
            phones = [p for c in (getattr(sub, "contacts", None) or []) for p in vcard_phones(sv(c, "vcard"))]
            if phones:
                ex["contact"] = {"name": sv(sub, "displayName"), "phone": phones[0], "phones": phones}
        if key in ("locationMessage", "liveLocationMessage"):
            ex["geo"] = {k: v for k, v in (("lat", num(sub, "degreesLatitude")), ("long", num(sub, "degreesLongitude")),
                                           ("title", sv(sub, "name")), ("address", sv(sub, "address"))) if v}
            add(" · ".join(x for x in (sv(sub, "name"), sv(sub, "address")) if x))
        if kind == "poll":
            answers = [sv(o, "optionName") for o in (getattr(sub, "options", None) or []) if sv(o, "optionName")]
            ex["poll"] = {"question": sv(sub, "name"), "answers": answers}
            add("Опрос: " + sv(sub, "name") + "".join(f"\n— {a}" for a in answers))
        break
    if has(m, "buttonsMessage"):
        b = m.buttonsMessage
        add(sv(b, "contentText"))
        add(sv(b, "footerText"))
        for x in getattr(b, "buttons", None) or []:
            add(sv(x, "buttonText", "displayText"))
    if has(m, "templateMessage"):
        t = getattr(m.templateMessage, "hydratedTemplate", None)
        add(sv(t, "hydratedContentText"))
        add(sv(t, "hydratedFooterText"))
        for x in getattr(t, "hydratedButtons", None) or []:
            if has(x, "urlButton"):
                url(sv(x, "urlButton", "URL") or sv(x, "urlButton", "url"), sv(x, "urlButton", "displayText"))
    if has(m, "listMessage"):
        add(sv(m.listMessage, "title"))
        add(sv(m.listMessage, "description"))
    if has(m, "interactiveMessage"):
        i = m.interactiveMessage
        add(sv(i, "header", "title"))
        add(sv(i, "body", "text"))
        add(sv(i, "footer", "text"))
        for x in getattr(getattr(i, "nativeFlowMessage", None), "buttons", None) or []:
            try:
                params = json.loads(sv(x, "buttonParamsJSON") or "{}")
            except ValueError:
                params = {}
            url(params.get("url") or params.get("merchant_url") or "", params.get("display_text") or "")
    if has(m, "groupInviteMessage"):
        g = m.groupInviteMessage
        add(sv(g, "caption"))
        add("Приглашение в группу: " + sv(g, "groupName") if sv(g, "groupName") else "")
        if sv(g, "inviteCode"):
            url("https://chat.whatsapp.com/" + sv(g, "inviteCode"), sv(g, "groupName") or "приглашение")
    if has(m, "productMessage"):
        p = getattr(m.productMessage, "product", None)
        add(sv(p, "title"))
        add(sv(p, "description"))
        url(sv(p, "url"))
    out: dict = {}
    for key in CONTEXT_FROM:  # пересылка, ответ, упоминания, рекламная карточка
        if not has(m, key):
            continue
        c = getattr(getattr(m, key), "contextInfo", None)
        if c is None:
            continue
        if getattr(c, "isForwarded", False):
            score = num(c, "forwardingScore") or 0
            out["fwd_from"] = "переслано много раз" if score >= 5 else "переслано"
            ex["forwarding_score"] = score
        if sv(c, "stanzaID"):
            out["reply_to"] = sv(c, "stanzaID")
        mentions = [jid_str(x) for x in (getattr(c, "mentionedJID", None) or []) if jid_str(x)]
        if mentions:
            ex["mentions"] = mentions
        ad = getattr(c, "externalAdReply", None)
        if ad is not None and (sv(ad, "sourceURL") or sv(ad, "title")):
            url(sv(ad, "sourceURL"))
            ex["ad"] = {k: v for k, v in (("title", sv(ad, "title")), ("url", sv(ad, "sourceURL")), ("body", sv(ad, "body")[:300])) if v}
        break
    if not texts and not ex.get("media") and not hidden:
        return None
    if hidden:
        ex["hidden_urls"] = hidden
    if any(has(m, k) for k in DOWNLOADABLE):
        ex["wa_media"] = media_ref(m)
    out.update(text="\n".join(texts), extra=ex, buttons=buttons)
    return out


def media_ref(m) -> str | None:
    """Ключи вложения (без превью) — чтобы скачать файл позже, только если сообщение окажется с признаками."""
    try:
        from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message as E2E
        x = E2E()
        x.CopyFrom(m)
        for key in DOWNLOADABLE:
            if x.HasField(key) and hasattr(getattr(x, key), "JPEGThumbnail"):
                getattr(x, key).ClearField("JPEGThumbnail")
        return base64.b64encode(x.SerializeToString()).decode()
    except Exception:  # noqa: BLE001 — без neonize (тесты) или необычный тип
        return None


# ── Служебные события групп ─────────────────────────────────────────────────────────────────────────────────────
# WebMessageInfo.StubType: как в Telegram — «добавил участника» (признак P6: привлечение), «вступил по ссылке» и т.д.
STUBS = {27: "добавил участника", 31: "вступил по ссылке", 141: "вступил по ссылке", 71: "вступил по заявке", 140: "вступил по заявке",
         28: "удалил участника", 32: "вышел из группы", 20: "создал чат", 29: "назначил администратора"}


def sender_info(user: str, server: str, name: str = "", alt=None, lid2pn: dict | None = None) -> dict | None:
    """Автор: номер телефона, если известен (в том числе через соответствие скрытого id номеру), иначе скрытый id."""
    if not user:
        return None
    lid = None
    if server == LID:
        lid = user
        au, aserver = split_jid(alt) if alt is not None else ("", "")
        if aserver == USER and au:
            user, server = au, USER
        elif lid2pn and lid2pn.get(user):
            user, server = lid2pn[user], USER
    phone = "+" + user if server == USER and user.isdigit() else None
    return {"key": person_key(user, server), "phone": phone, "name": (name or "").strip() or None,
            "jid": f"{user}@{server}", "lid": lid}


def history_record(chat: str, wmi, pushnames: dict | None = None, lid2pn: dict | None = None) -> dict | None:
    """Сообщение из истории (WebMessageInfo) → запись для сохранения."""
    key = getattr(wmi, "key", None)
    wa_id = sv(key, "ID")
    if not wa_id:
        return None
    from_me = bool(getattr(key, "fromMe", False))
    who = sv(key, "participant") or sv(wmi, "participant")
    user, server = split_jid(who)
    name = sv(wmi, "pushName") or (pushnames or {}).get(f"{user}@{server}", "")
    rec = {"chat": chat, "id": wa_id, "from_me": from_me, "ts": to_dt(getattr(wmi, "messageTimestamp", 0)),
           "sender": sender_info(user, server, name, lid2pn=lid2pn)}
    stub = getattr(wmi, "messageStubType", 0) or 0
    if stub:
        action = STUBS.get(int(stub))
        if not action:
            return None
        targets = [sender_info(*split_jid(p), lid2pn=lid2pn) for p in (getattr(wmi, "messageStubParameters", None) or []) if "@" in str(p)]
        rec["stub"] = (action, [t for t in targets if t])
        return rec
    c = content(getattr(wmi, "message", None)) if has(wmi, "message") else None
    if not c:
        return None
    rec["content"] = c
    return rec


def live_record(ev, lid2pn: dict | None = None) -> dict | None:
    """Новое сообщение (событие MessageEv) → запись для сохранения."""
    info = getattr(ev, "Info", None)
    src = getattr(info, "MessageSource", None)
    chat = jid_str(getattr(src, "Chat", None))
    wa_id = sv(info, "ID")
    if not chat or not wa_id:
        return None
    c = content(getattr(ev, "Message", None))
    if not c:
        return None
    user, server = split_jid(getattr(src, "Sender", None))
    return {"chat": chat, "id": wa_id, "from_me": bool(getattr(src, "IsFromMe", False)), "ts": to_dt(getattr(info, "Timestamp", 0)),
            "sender": sender_info(user, server, sv(info, "Pushname"), alt=getattr(src, "SenderAlt", None), lid2pn=lid2pn), "content": c}


def group_event_records(ev, lid2pn: dict | None = None) -> list[dict]:
    """Изменение состава группы в реальном времени (GroupInfoEvent) → служебные записи, как в истории."""
    chat = jid_str(getattr(ev, "JID", None))
    if not chat:
        return []
    actor = sender_info(*split_jid(getattr(ev, "Sender", None)), sv(ev, "Notify"), lid2pn=lid2pn)
    ts = to_dt(getattr(ev, "Timestamp", 0)) or datetime.utcnow()
    out = []
    for field, kind in (("Join", "join"), ("Leave", "leave"), ("Promote", "promote")):
        people = [sender_info(*split_jid(j), lid2pn=lid2pn) for j in (getattr(ev, field, None) or [])]
        people = [p for p in people if p]
        if not people:
            continue
        by_other = actor and all(p["key"] != actor["key"] for p in people)
        if kind == "join":
            action = "добавил участника" if by_other else ("вступил по заявке" if "request" in sv(ev, "JoinReason") else "вступил по ссылке")
        elif kind == "leave":
            action = "удалил участника" if by_other else "вышел из группы"
        else:
            action = "назначил администратора"
        sid = f"{chat}:{kind}:{sv(ev, 'ParticipantVersionID') or ts.isoformat()}:{','.join(p['jid'] for p in people)}"
        out.append({"chat": chat, "id": "event:" + hashlib.sha1(sid.encode()).hexdigest()[:20], "from_me": False, "ts": ts,
                    "sender": actor if by_other or kind == "promote" else people[0], "stub": (action, people), "synthetic": True})
    return out


def group_fields(info, lid2pn: dict | None = None) -> dict:
    """Сведения о группе (GroupInfo): название, описание, участники с ролями, дата создания, сообщество."""
    owner = {split_jid(getattr(info, "OwnerJID", None))[0], split_jid(getattr(info, "OwnerPN", None))[0]} - {""}
    people = []
    for p in getattr(info, "Participants", None) or []:
        user, server = split_jid(getattr(p, "JID", None))
        pn_user, pn_server = split_jid(getattr(p, "PhoneNumber", None))
        lid_user, _ = split_jid(getattr(p, "LID", None))
        if server == LID and pn_user:
            if lid2pn is not None:
                lid2pn[user] = pn_user
            user, server = pn_user, USER
        elif lid_user and lid2pn is not None and server == USER:
            lid2pn[lid_user] = user
        s = sender_info(user, server, sv(p, "DisplayName"), lid2pn=lid2pn)
        if not s:
            continue
        role = "creator" if (getattr(p, "IsSuperAdmin", False) and (user in owner or not owner)) else \
            ("admin" if getattr(p, "IsAdmin", False) or getattr(p, "IsSuperAdmin", False) else "member")
        people.append({**s, "role": role})
    created = to_dt(getattr(info, "GroupCreated", 0))
    extra = {k: v for k, v in (
        ("jid", jid_str(getattr(info, "JID", None))), ("created", created.isoformat() if created else None),
        ("owner", "+" + next(iter(owner)) if owner and next(iter(owner)).isdigit() else None),
        ("announce", bool(getattr(getattr(info, "GroupAnnounce", None), "IsAnnounce", False)) or None),
        ("locked", bool(getattr(getattr(info, "GroupLocked", None), "IsLocked", False)) or None),
        ("community", bool(getattr(getattr(info, "GroupParent", None), "IsParent", False)) or None),
        ("community_jid", jid_str(getattr(getattr(info, "GroupLinkedParent", None), "LinkedParentJID", None)) or None),
        ("ephemeral", bool(getattr(getattr(info, "GroupEphemeral", None), "IsEphemeral", False)) or None)) if v}
    return {"title": sv(info, "GroupName", "Name") or None, "description": sv(info, "GroupTopic", "Topic") or None,
            "participants": people, "extra": extra}


def chat_row(info) -> dict:
    """Строка списка «Чаты аккаунта» для выбора на сайте — без участников и сообщений."""
    g = group_fields(info)
    kind = "community" if g["extra"].get("community") else ("announcement" if g["extra"].get("announce") else "group")
    return {"jid": g["extra"].get("jid"), "title": g["title"] or "Без названия", "kind": kind, "participants": len(g["participants"]),
            "description": (g["description"] or "")[:500] or None}


# ── Запись в базу ───────────────────────────────────────────────────────────────────────────────────────────────
def ensure_channel(db, jid: str, title: str | None = None) -> Channel:
    c = db.scalars(select(Channel).where(Channel.tg_id == chat_key(jid))).first()
    if c is None:
        c = Channel(tg_id=chat_key(jid), platform=PLATFORM, title=title or jid, type="group", extra={"jid": jid})
        db.add(c)
    c.platform = PLATFORM
    if title:
        c.title = title
    c.extra = {**(c.extra or {}), "jid": jid}
    c.last_parsed_at = datetime.utcnow()
    db.flush()
    return c


def _person(st, s: dict | None) -> int | None:
    if not s:
        return None
    extra = {"wa_jid": s["jid"], **({"lid": s["lid"]} if s.get("lid") else {})}
    return st.person(tg_user_id=s["key"], first_name=s.get("name"), phone=s.get("phone"), extra=extra)


def write_records(chat: str, records: list[dict], keywords: list[dict], title: str | None = None) -> dict:
    """Пачка записей одного чата → БД одной транзакцией. Повторы не пишутся (уникальность chat + id)."""
    from serpin_tg import archive
    from serpin_tg.store import Store
    out = {"saved": 0, "edited": 0, "deleted": 0}
    with session_scope() as db:
        channel = ensure_channel(db, chat, title)
        st = Store(db, keywords)
        for r in records:
            c = r.get("content") or {}
            if "revoke" in c:
                out["deleted"] += st.mark_deleted(channel.id, [msg_key(c["revoke"])])
                continue
            if "edit" in c:
                out["edited"] += st.edit(channel.id, msg_key(c["edit"]), c.get("text", ""), c.get("extra"),
                                         (r.get("ts") or datetime.utcnow()).isoformat())
                continue
            ts = r.get("ts") or datetime.utcnow()
            sender_id = _person(st, r.get("sender"))
            base = {"chat": chat, "wa_id": r["id"], "date": ts, "sender": (r.get("sender") or {}).get("jid")}
            meta = {"wa_id": r["id"], "wa_from_me": r.get("from_me") or None, **({"wa_synthetic": True} if r.get("synthetic") else {})}
            meta = {k: v for k, v in meta.items() if v is not None}
            if r.get("stub"):
                action, targets = r["stub"]
                ids = [str(t["key"]) for t in targets]
                for t in targets:  # кого добавили — тоже участники группы
                    pid = _person(st, t)
                    if pid and action in ("добавил участника", "вступил по ссылке", "вступил по заявке"):
                        st.member(channel.id, pid)
                st.message(channel, tg_message_id=msg_key(r["id"]), date=ts, sender_id=sender_id, service_action=action,
                           service_target=", ".join(ids) or None, extra=meta,
                           archive={**base, "service_action": action, "targets": [t["jid"] for t in targets]})
                continue
            extra = {**meta, **(c.get("extra") or {})}
            if extra.get("mentions"):
                extra["mention_ids"] = [person_key(*split_jid(j)) for j in extra["mentions"]]
            saved = st.message(channel, tg_message_id=msg_key(r["id"]), date=ts, text=c.get("text", ""), sender_id=sender_id,
                               fwd_from=c.get("fwd_from"), buttons=c.get("buttons") or None,
                               reply_to_msg_id=msg_key(c["reply_to"]) if c.get("reply_to") else None, extra=extra,
                               archive={**base, "text": c.get("text", ""), "fwd_from": c.get("fwd_from"),
                                        "extra": {k: v for k, v in extra.items() if k != "wa_media"}})
            if saved is not None and sender_id:
                st.member(channel.id, sender_id)
        st.finish()
        out["saved"] = st.saved
        out["channel_id"] = channel.id
        records_archive = st.archive
    archive.append_many("whatsapp_messages", records_archive)
    return out


def write_group(jid: str, g: dict) -> int:
    """Участники с ролями (P2: администраторы и создатели), число участников и снимок роста.
    Пакетом: известные люди и членства читаются двумя запросами, новые добавляются разом (сотни участников — за секунды)."""
    from serpin_tg.models import Membership, Person
    from serpin_tg.store import ROLE_RANK, Store
    now = datetime.utcnow()
    with session_scope() as db:
        c = ensure_channel(db, jid, g.get("title"))
        c.description = g.get("description")
        c.participants_count = len(g["participants"])
        c.extra = {**(c.extra or {}), **g.get("extra", {})}
        people = {p["key"]: p for p in g["participants"]}
        known = {x.tg_user_id: x for x in db.scalars(select(Person).where(Person.tg_user_id.in_(list(people))))} if people else {}
        for key, p in people.items():
            x = known.get(key)
            if x is None:
                x = Person(tg_user_id=key, first_name=p.get("name"), phone=p.get("phone"), is_bot=False,
                           extra={"wa_jid": p["jid"], **({"lid": p["lid"]} if p.get("lid") else {})})
                db.add(x)
                known[key] = x
            else:
                x.first_name, x.phone, x.last_seen = x.first_name or p.get("name"), x.phone or p.get("phone"), now
        db.flush()
        ms = {m.person_id: m for m in db.scalars(select(Membership).where(Membership.channel_id == c.id))}
        for key, p in people.items():
            pid = known[key].id
            m = ms.get(pid)
            if m is None:
                db.add(Membership(channel_id=c.id, person_id=pid, role=p["role"]))
            else:
                if ROLE_RANK.get(p["role"], 0) > ROLE_RANK.get(m.role, 0):
                    m.role = p["role"]
                m.last_seen = now
        st = Store(db, [])
        st.snapshot(c.id, len(people), None, None)
        st.channel_city(c.id)
        return c.id


def oldest_anchor(db, channel_id: int) -> tuple[str, bool, int, datetime] | None:
    """Самое старое сохранённое настоящее сообщение — от него телефон отдаёт историю глубже."""
    for m in db.scalars(select(Message).where(Message.channel_id == channel_id).order_by(Message.date).limit(30)):
        ex = m.extra or {}
        if ex.get("wa_id") and not ex.get("wa_synthetic"):
            return ex["wa_id"], bool(ex.get("wa_from_me")), int(m.date.replace(tzinfo=timezone.utc).timestamp()), m.date
    return None


# ── Выбор чатов: на сайте (wa_chats) или командой; локальная копия на случай, если сервера нет ───────────────────
SELECTED, GROUPS = "wa_selected", "wa_groups"


def _local_set(key: str, value) -> None:
    # SyncState.value — до 100 символов: списки храним в нескольких строках
    data = json.dumps(value, ensure_ascii=False)
    with session_scope() as db:
        parts = [data[i:i + 95] for i in range(0, len(data), 95)] or [""]
        for old in db.scalars(select(SyncState).where(SyncState.key.like(key + ":%"))):
            db.delete(old)
        db.merge(SyncState(key=key, value=str(len(parts))))
        for i, p in enumerate(parts):
            db.merge(SyncState(key=f"{key}:{i}", value=p))


def local_get(key: str, default):
    with session_scope() as db:
        head = db.get(SyncState, key)
        if not head or not (head.value or "").isdigit():
            return default
        parts = [db.get(SyncState, f"{key}:{i}") for i in range(int(head.value))]
    try:
        return json.loads("".join(p.value or "" for p in parts if p))
    except ValueError:
        return default


def cap(jids: list[str]) -> list[str]:
    out = []
    for j in jids:
        if j and j not in out:
            out.append(j)
    return out[:max(1, min(ws.WA_MAX_CHATS, 3))]


def server_selected() -> list[str] | None:
    """Выбранные на сайте группы (первые 3 по времени выбора). None — сервера нет или он недоступен."""
    from serpin_tg import control
    if not control.enabled():
        return None
    try:
        with control._eng().connect() as c:
            return cap([r[0] for r in c.execute(text(f"select jid from {control._t('wa_chats')} where selected order by selected_at nulls last, jid"))])
    except Exception as e:  # noqa: BLE001
        log.warning("Выбор чатов WhatsApp с сайта недоступен: %s", e)
        return None


def selected() -> list[str]:
    s = server_selected()
    if s is None:
        return cap(local_get(SELECTED, []))
    local_set_safe(SELECTED, s)
    return s


def local_set_safe(key: str, value) -> None:
    try:
        if local_get(key, None) != value:
            _local_set(key, value)
    except Exception as e:  # noqa: BLE001
        log.warning("Локальная запись %s: %s", key, e)


def select_chats(jids: list[str]) -> list[str]:
    """Команда wa-select: новый выбор (не больше 3) — локально и на сайте."""
    from serpin_tg import control
    chosen = cap(jids)
    _local_set(SELECTED, chosen)
    if control.enabled():
        with control._eng().begin() as c:
            c.execute(text(f"update {control._t('wa_chats')} set selected = false where selected and not (jid = any(:j))"), {"j": chosen})
            for j in chosen:
                c.execute(text(f"insert into {control._t('wa_chats')} (jid, title, selected, selected_by) values (:j, :t, true, 'командная строка') "
                               "on conflict (jid) do update set selected = true, selected_by = coalesce(wa_chats.selected_by, 'командная строка')"),
                          {"j": j, "t": next((g["title"] for g in local_get(GROUPS, []) if g["jid"] == j), j)})
    return chosen


def publish_chats(rows: list[dict]) -> None:
    """Список групп аккаунта → сайт (только названия и число участников; выбор сайт ставит сам)."""
    from serpin_tg import control
    local_set_safe(GROUPS, [{"jid": r["jid"], "title": r["title"], "participants": r["participants"]} for r in rows])
    if not control.enabled() or not rows:
        return
    try:
        with control._eng().begin() as c:
            for r in rows:
                c.execute(text(
                    f"insert into {control._t('wa_chats')} (jid, title, kind, participants, description, seen_at) "
                    "values (:jid, :title, :kind, :participants, :description, now()) on conflict (jid) do update set "
                    "title = excluded.title, kind = excluded.kind, participants = excluded.participants, "
                    "description = excluded.description, seen_at = now(), left_at = null"), r)
            c.execute(text(f"update {control._t('wa_chats')} set left_at = now() where left_at is null and not (jid = any(:j))"),
                      {"j": [r["jid"] for r in rows]})
    except Exception as e:  # noqa: BLE001
        log.warning("Список чатов WhatsApp не отправлен: %s", e)


def chat_state(jid: str, **fields) -> None:
    """Состояние сбора выбранной группы — сайт показывает его в «Чатах аккаунта»."""
    from serpin_tg import control
    if not control.enabled() or not fields:
        return
    cols = {k: v for k, v in fields.items() if k in ("channel_id", "status", "messages", "history_until", "error", "last_msg_at")}
    try:
        with control._eng().begin() as c:
            c.execute(text(f"update {control._t('wa_chats')} set {', '.join(f'{k} = :{k}' for k in cols)}, collected_at = now() where jid = :jid"),
                      {**cols, "jid": jid})
    except Exception as e:  # noqa: BLE001
        log.debug("Состояние чата %s: %s", jid, e)


def heartbeat(**state) -> None:
    """worker_state.whatsapp: на связи ли сборщик WhatsApp, нужен ли вход, сколько собрано."""
    from serpin_tg import control, mirror
    mirror.state("whatsapp", state)
    if not control.enabled():
        return
    try:
        with control._eng().begin() as c:
            c.execute(text(f"insert into {control._t('worker_state')} (key, value, updated_at) values ('whatsapp', cast(:v as jsonb), now()) "
                           "on conflict (key) do update set value = excluded.value, updated_at = now()"),
                      {"v": json.dumps({**state, "at": datetime.utcnow().isoformat(timespec="seconds")}, ensure_ascii=False, default=str)})
    except Exception as e:  # noqa: BLE001
        log.warning("Состояние WhatsApp не отправлено: %s", e)


def mask_phone(p: str | None) -> str | None:
    """Номер полностью, в читаемом виде (+7 747 123 45 86). Скрывать не нужно: доступ к сайту — только сотрудникам."""
    d = re.sub(r"\D", "", p or "")
    if len(d) == 11:
        return f"+{d[0]} {d[1:4]} {d[4:7]} {d[7:9]} {d[9:]}"
    return f"+{d}" if len(d) >= 7 else None


# ── Подключение и наблюдение ────────────────────────────────────────────────────────────────────────────────────
def device_props():
    """Как назовётся устройство в «Связанных устройствах» телефона и сколько истории просить при привязке."""
    from neonize.proto.waCompanionReg.WAWebProtobufsCompanionReg_pb2 import DeviceProps
    p = DeviceProps(os="SERPIN", platformType=getattr(DeviceProps, "DESKTOP", DeviceProps.SAFARI))
    try:
        p.requireFullSync = False
        p.historySyncConfig.fullSyncDaysLimit = ws.WA_HISTORY_DAYS
        p.historySyncConfig.recentSyncDaysLimit = ws.WA_HISTORY_DAYS
    except (AttributeError, ValueError):
        pass
    return p


# ── Управление с сайта: вход по QR и команды (таблицы wa_login, wa_commands — server.py) ─────────────────────
COMMANDS = ("refresh_groups", "reload_history", "reconnect", "logout")


def publish_qr(code: str | None) -> None:
    """QR для входа — на сайт (видит только admin). None — вход выполнен, QR убрать."""
    from serpin_tg import control
    if not control.enabled():
        return
    try:
        uri = None
        if code:
            import segno
            uri = segno.make_qr(code).svg_data_uri(scale=6, border=2)
        with control._eng().begin() as c:
            c.execute(text(f"insert into {control._t('wa_login')} (key, qr, expires_at, updated_at) values ('qr', :q, now() + interval '20 seconds', now()) "
                           "on conflict (key) do update set qr = excluded.qr, expires_at = excluded.expires_at, updated_at = now()"), {"q": uri})
    except Exception as e:  # noqa: BLE001
        log.warning("QR на сайт не отправлен: %s", e)


def take_commands() -> list[dict]:
    """Новые команды с сайта (admin): забираются по одной, статус — в той же таблице."""
    from serpin_tg import control
    if not control.enabled():
        return []
    try:
        with control._eng().begin() as c:
            rows = [dict(r) for r in c.execute(text(
                f"update {control._t('wa_commands')} set status = 'running', started_at = now() where id in "
                f"(select id from {control._t('wa_commands')} where status = 'new' order by id limit 5) returning id, command, arg")).mappings()]
        return sorted(rows, key=lambda r: r["id"])
    except Exception as e:  # noqa: BLE001
        log.debug("Команды с сайта недоступны: %s", e)
        return []


def finish_command(cid: int, ok: bool, result: str) -> None:
    from serpin_tg import control
    try:
        with control._eng().begin() as c:
            c.execute(text(f"update {control._t('wa_commands')} set status = :s, result = :r, done_at = now() where id = :id"),
                      {"s": "done" if ok else "failed", "r": result[:500], "id": cid})
    except Exception as e:  # noqa: BLE001
        log.warning("Команда %s: %s", cid, e)


# ── Ссылки-приглашения в группы WhatsApp, найденные в сообщениях: группа узнаётся без вступления (для графа связей) ──
INVITE_RE = re.compile(r"chat\.whatsapp\.com/(?:invite/)?([A-Za-z0-9]{12,40})", re.I)


def invite_codes() -> dict[str, list[int]]:
    """Код приглашения → в каких чатах (id) найдена ссылка. Источник — реквизиты всех сообщений (Telegram и WhatsApp)."""
    from serpin_tg.models import Identifier, IdentifierOccurrence
    out: dict[str, set] = {}
    with session_scope() as db:
        q = (select(Identifier.value_normalized, IdentifierOccurrence.channel_id)
             .join(IdentifierOccurrence, IdentifierOccurrence.identifier_id == Identifier.id)
             .where(Identifier.value_normalized.like("%chat.whatsapp.com/%")))
        for value, cid in db.execute(q):
            m = INVITE_RE.search(value or "")
            if m:
                out.setdefault(m.group(1), set()).add(cid)
        for ch in db.scalars(select(Channel).where(Channel.description.like("%chat.whatsapp.com/%"))):
            for code in INVITE_RE.findall(ch.description or ""):
                out.setdefault(code, set()).add(ch.id)
    return {k: sorted(x for x in v if x) for k, v in out.items()}


def known_links() -> set[str]:
    from serpin_tg import control
    if not control.enabled():
        return set(local_get("wa_links", {}))
    try:
        with control._eng().connect() as conn:
            return {r[0] for r in conn.execute(text(f"select code from {control._t('wa_links')}"))}
    except Exception:  # noqa: BLE001
        return set()


def save_link(code: str, row: dict) -> None:
    from serpin_tg import control
    cache = local_get("wa_links", {})
    cache[code] = {k: row.get(k) for k in ("jid", "title")}
    local_set_safe("wa_links", cache)
    if not control.enabled():
        return
    try:
        with control._eng().begin() as conn:
            conn.execute(text(f"insert into {control._t('wa_links')} (code, jid, title, participants, description, error, resolved_at) "
                              "values (:code, :jid, :title, :participants, :description, :error, now()) on conflict (code) do update set "
                              "jid = excluded.jid, title = excluded.title, participants = excluded.participants, "
                              "description = excluded.description, error = excluded.error, resolved_at = now()"),
                         {"code": code, **{k: row.get(k) for k in ("jid", "title", "participants", "description", "error")}})
    except Exception as e:  # noqa: BLE001
        log.warning("Ссылка %s не отправлена: %s", code, e)


# ── Один сборщик на сессию: второй запуск отключил бы первый («сессия заменена») ─────────────────────────────
class SingleInstance:
    def __init__(self, path):
        self.path, self.f = path, None

    def __enter__(self):
        self.f = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise RuntimeError("Сборщик WhatsApp уже запущен в другом окне. Второй запуск с той же сессией отключил бы первый — "
                               "закройте лишнее окно (или подождите, пока оно завершится).") from None
        return self

    def __exit__(self, *exc):
        try:
            self.f.close()
        except Exception:  # noqa: BLE001
            pass


# Сообщения библиотеки, которые не означают ошибку сбора (их видно в журнале whatsmeow, но не в окне сборщика)
QUIET = ("no session found for user", "Error sending close to websocket", "duplicate contacts found", "failed to decrypt",
         "Failed to handle retry receipt", "didn't find sender key", "untrusted identity", "Failed to fetch app state",
         "mismatching LTHash", "fetch of app state", "Unavailable message", "Got 515 code", "websocket: close")


class QuietLibrary(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name.startswith("neonize.utils.ffmpeg"):
            return False  # ffmpeg нужен только для отправки стикеров и голосовых — сборщик ничего не отправляет
        if record.name.lower().startswith("whatsmeow"):
            msg = record.getMessage()
            return not any(q.lower() in msg.lower() for q in QUIET) and record.levelno >= logging.WARNING
        return True


def quiet_logs() -> None:
    f = QuietLibrary()
    for h in logging.getLogger().handlers:
        h.addFilter(f)
    for name in ("whatsmeow", "whatsmeow.Client", "Whatsmeow.Database", "neonize", "neonize.utils.ffmpeg"):
        logging.getLogger(name).addFilter(f)


ANCHORS = "wa_anchors"
GAPS = "wa_gaps"  # незакрытые пропуски: группа → время последнего сообщения, сохранённого до перерыва
ANSWER_WAIT = 90  # секунд ждать ответа телефона на запрос истории


def newest_saved(db, channel_id: int) -> int | None:
    """Время последнего сохранённого настоящего сообщения группы (UTC, секунды)."""
    for m in db.scalars(select(Message).where(Message.channel_id == channel_id).order_by(Message.date.desc()).limit(30)):
        if (m.extra or {}).get("wa_id") and not (m.extra or {}).get("wa_synthetic"):
            return int(m.date.replace(tzinfo=timezone.utc).timestamp())
    return None


class WaCollector:
    """События WhatsApp приходят из потоков библиотеки и сразу кладутся в очередь; вся работа с БД и запросы —
    в одном рабочем цикле (основной поток), поэтому записи идут пачками и без гонок.

    Сессия не теряется: обрыв сети библиотека переживает сама; если соединение всё же закрылось — новое подключение
    с той же сессией (паузы 5 с → 5 мин). Если WhatsApp завершил сеанс устройства (вышли на телефоне, долго не было
    телефона в сети) — сборщик не закрывается, а показывает новый QR в окне и на сайте."""

    def __init__(self, client=None):
        from serpin_tg.detector import load_keywords
        self._own_client = client is None
        self.client = client or self._make_client()
        self.q: queue.Queue = queue.Queue(maxsize=100_000)
        self.selected: list[str] = []
        self.cids: dict[str, int] = {}
        self.names: dict[str, str] = {}
        self.pushnames: dict[str, str] = {}
        self.lid2pn: dict[str, str] = {}
        # самое новое сообщение группы (id и время, без текста) — от него телефон отдаёт историю; хранится между запусками
        self.anchors: dict[str, tuple[str, bool, int]] = {k: tuple(v) for k, v in local_get(ANCHORS, {}).items()}
        self.buffer: dict[str, list[dict]] = {}  # история невыбранных групп — только в памяти и недолго
        self.buffer_until = time.time() + ws.WA_BUFFER_MINUTES * 60
        self.hist: dict[str, dict] = {}  # дозагрузка истории: в процессе / готово
        # пропуски после простоя: идём от самого нового сообщения назад до последнего сохранённого до перерыва
        self.gaps: dict[str, int] = {k: int(v) for k, v in local_get(GAPS, {}).items()}
        self.gap_run: dict[str, dict] = {}
        self.down_at: float | None = None
        self.backlog_total = self.backlog_got = 0
        self.backlog_done, self.backlog_at = False, time.time()  # WhatsApp сам отдаёт накопленное за время без связи, по порядку
        self.connected = threading.Event()
        self.status, self.phone, self.stopping = "запуск", None, False
        self.stats = {"saved": 0, "history": 0, "history_packs": 0}
        self.group_at: dict[str, float] = {}
        self.selected_at: dict[str, float] = {}
        self.since = None
        self.reconnect_at, self.backoff = None, 5
        with session_scope() as db:
            self.keywords = load_keywords(db)
        self._register()

    @staticmethod
    def _make_client():
        from neonize.client import NewClient
        return NewClient(str(ws.path(ws.WA_SESSION)), props=device_props())

    # события (потоки neonize) — только разбор и очередь
    def _register(self) -> None:
        from neonize import events as E
        ev = self.client.event
        ev.qr(self._on_qr)
        put = self.q.put
        ev(E.ConnectedEv)(lambda c, e: (self.connected.set(), put(("connected", None))))
        ev(E.PairStatusEv)(lambda c, e: put(("paired", jid_str(getattr(e, "ID", None)))))
        ev(E.LoggedOutEv)(lambda c, e: put(("logged_out", str(getattr(e, "Reason", "")))))
        ev(E.TemporaryBanEv)(lambda c, e: put(("banned", str(getattr(e, "Code", "")) + " " + str(getattr(e, "Expire", "")))))
        ev(E.ConnectFailureEv)(lambda c, e: put(("failure", str(getattr(e, "Reason", "")) + " " + sv(e, "Message"))))
        ev(E.StreamReplacedEv)(lambda c, e: put(("replaced", None)))
        ev(E.DisconnectedEv)(lambda c, e: (self.connected.clear(), put(("net_down", None))))
        ev(E.KeepAliveTimeoutEv)(lambda c, e: put(("net_down", None)))
        ev(E.KeepAliveRestoredEv)(lambda c, e: put(("net_up", None)))
        ev(E.HistorySyncEv)(lambda c, e: self._safe(self._on_history, e))
        ev(E.OfflineSyncPreviewEv)(lambda c, e: put(("backlog", int(getattr(e, "Message", 0) or 0))))
        ev(E.OfflineSyncCompletedEv)(lambda c, e: put(("backlog_done", None)))
        ev(E.MessageEv)(lambda c, e: self._safe(self._on_message, e))
        ev(E.GroupInfoEv)(lambda c, e: self._safe(self._on_group_event, e))
        ev(E.JoinedGroupEv)(lambda c, e: put(("groups", None)))

    def _safe(self, fn, e) -> None:
        try:
            fn(e)
        except Exception:  # noqa: BLE001 — ошибка одного события не должна обрывать соединение
            log.exception("Ошибка события WhatsApp")

    def _on_qr(self, _client, data: bytes) -> None:
        import segno
        code = data.decode() if isinstance(data, bytes) else str(data)
        path = ws.path("data/whatsapp_qr.png")
        segno.make_qr(code).save(str(path), scale=8, border=2)
        say("\nВход в WhatsApp: телефон → ⋮ (или Настройки) → Связанные устройства → Привязка устройства → наведите камеру.")
        say(f"QR есть и на сайте (WhatsApp, видит admin), и картинкой {path}. Обновляется каждые ~20 секунд.\n")
        segno.make_qr(code).terminal(compact=True)
        self.q.put(("qr", code))

    def _on_message(self, e) -> None:
        src = getattr(getattr(e, "Info", None), "MessageSource", None)
        chat = jid_str(getattr(src, "Chat", None))
        if self.backlog_total:
            self.backlog_got += 1  # только счёт, для показа хода загрузки
        if not chat.endswith("@" + GROUP):
            return  # личные переписки аккаунта не собираются
        info = e.Info
        at = int((to_dt(getattr(info, "Timestamp", 0)) or datetime.utcnow()).replace(tzinfo=timezone.utc).timestamp())
        if time.time() - at > 300:
            self.backlog_at = time.time()
        if chat not in self.anchors or at >= self.anchors[chat][2]:  # запоздавшее старое сообщение не сдвигает точку назад
            self.anchors[chat] = (sv(info, "ID"), bool(getattr(src, "IsFromMe", False)), at)
        if chat in self.selected:
            r = live_record(e, self.lid2pn)
            if r:
                self.q.put(("rec", r))

    def _on_history(self, e) -> None:
        data = getattr(e, "Data", None)
        if data is None:
            return
        kind = getattr(data, "syncType", None)
        on_demand = kind == 6
        for p in getattr(data, "pushnames", None) or []:
            if sv(p, "ID") and sv(p, "pushname"):
                self.pushnames[jid_str(sv(p, "ID"))] = sv(p, "pushname")
        for mp in getattr(data, "phoneNumberToLidMappings", None) or []:
            lu, pu = split_jid(sv(mp, "lidJID"))[0], split_jid(sv(mp, "pnJID"))[0]
            if lu and pu:
                self.lid2pn[lu] = pu
        groups = mine = buffered = 0
        for conv in getattr(data, "conversations", None) or []:
            chat = jid_str(sv(conv, "ID"))
            if not chat.endswith("@" + GROUP):
                continue
            groups += 1
            if sv(conv, "name"):
                self.names[chat] = sv(conv, "name")
            msgs = [getattr(x, "message", None) for x in (getattr(conv, "messages", None) or [])]
            newest = max((w for w in msgs if w is not None and to_dt(getattr(w, "messageTimestamp", 0))),
                         key=lambda w: to_dt(w.messageTimestamp), default=None)
            if newest is not None and sv(newest, "key", "ID"):
                at = int(to_dt(newest.messageTimestamp).replace(tzinfo=timezone.utc).timestamp())
                if chat not in self.anchors or at > self.anchors[chat][2]:
                    self.anchors[chat] = (sv(newest, "key", "ID"), bool(getattr(newest.key, "fromMe", False)), at)
            if chat in self.selected:
                recs = [r for r in (history_record(chat, w, self.pushnames, self.lid2pn) for w in msgs if w is not None) if r]
                mine += len(recs)
                for r in recs:
                    self.q.put(("rec", r))
                if on_demand:
                    old = min((w for w in msgs if w is not None and to_dt(getattr(w, "messageTimestamp", 0)) and sv(w, "key", "ID")),
                              key=lambda w: to_dt(w.messageTimestamp), default=None)
                    oldest = None if old is None else (sv(old, "key", "ID"), bool(getattr(old.key, "fromMe", False)),
                                                       int(to_dt(old.messageTimestamp).replace(tzinfo=timezone.utc).timestamp()))
                    self.q.put(("history_page", (chat, len(msgs), oldest)))
            elif time.time() < self.buffer_until:
                buf = self.buffer.setdefault(chat, [])
                if len(buf) < ws.WA_BUFFER_PER_CHAT:
                    recs = [r for r in (history_record(chat, w, self.pushnames, self.lid2pn) for w in msgs if w is not None) if r]
                    buf.extend(recs)
                    buffered += len(recs)
        self.q.put(("history_pack", (kind, groups, mine, buffered)))

    def _on_group_event(self, e) -> None:
        chat = jid_str(getattr(e, "JID", None))
        if chat in self.selected:
            for r in group_event_records(e, self.lid2pn):
                self.q.put(("rec", r))
            self.q.put(("group_refresh", chat))

    # подключение
    def _connect(self, client) -> None:
        try:
            client.connect()
        except Exception as e:  # noqa: BLE001
            self.q.put(("failure", f"{type(e).__name__}: {e}"))
        finally:
            self.q.put(("disconnected", client))

    def start_client(self) -> None:
        threading.Thread(target=self._connect, args=(self.client,), name="whatsapp", daemon=True).start()

    def restart_client(self, out=say, delay: float | None = None) -> None:
        """Новое подключение с той же сессией (после обрыва) или с чистой (после выхода — будет QR)."""
        self.connected.clear()
        old = self.client
        try:
            old.stop()
        except Exception:  # noqa: BLE001
            pass
        self.reconnect_at = time.time() + (self.backoff if delay is None else delay)
        out(f"{datetime.now():%H:%M:%S} переподключение к WhatsApp через {int(self.reconnect_at - time.time())} с")

    def jid(self, chat: str):
        from neonize.utils.jid import build_jid
        user, server = split_jid(chat)
        return build_jid(user, server)

    def refresh_groups(self) -> list[dict]:
        rows = [chat_row(g) for g in self.client.get_joined_groups()]
        rows = [r for r in rows if r["jid"]]
        for r in rows:
            self.names[r["jid"]] = r["title"]
        publish_chats(rows)
        return rows

    def refresh_group(self, chat: str) -> None:
        g = group_fields(self.client.get_group_info(self.jid(chat)), self.lid2pn)
        if g.get("title"):
            self.names[chat] = g["title"]
        self.cids[chat] = write_group(chat, g)
        self.group_at[chat] = time.time()

    def open_gap(self, chat: str, since: int | None) -> None:
        """Запомнить, с какого времени проверить пропуск. Незакрытый пропуск не сужается, проход начинается заново с самого нового."""
        if since is None:
            return
        floor = int(time.time()) - ws.WA_HISTORY_DAYS * 86400
        self.gaps[chat] = max(min(since, self.gaps.get(chat, since)), floor)
        with session_scope() as db:
            n = db.scalar(select(func.count()).select_from(Message).where(Message.channel_id == self.cids.get(chat)))
        self.gap_run[chat] = {"cursor": None, "sent": 0, "tries": 0, "blind": 0, "rounds": 0, "wait": 0, "pages": 0, "had": n or 0}
        local_set_safe(GAPS, self.gaps)

    def close_gap(self, chat: str, why: str, out=say) -> None:
        since, g = self.gaps.pop(chat, None), self.gap_run.pop(chat, {})
        local_set_safe(GAPS, self.gaps)
        with session_scope() as db:
            n = db.scalar(select(func.count()).select_from(Message).where(Message.channel_id == self.cids.get(chat))) or 0
        added = n - g.get("had", n)
        if added or not why.startswith("пропусков нет"):
            out(f"{datetime.now():%H:%M:%S} «{self.names.get(chat, chat)}»: {why} (проверено с {datetime.fromtimestamp(since or 0):%d.%m %H:%M}, новых сообщений {added})")

    def gap_step(self, chat: str) -> bool:
        """Один запрос по пропуску. True — запрос отправлен. Сначала просим «от текущего момента» (не дожидаясь, пока WhatsApp
        отдаст всё накопленное), а если телефон так не отвечает — от самого нового полученного сообщения."""
        now, since = time.time(), self.gaps[chat]
        g = self.gap_run.get(chat)
        if g is None:
            self.open_gap(chat, since)
            g = self.gap_run[chat]
        if now < g["wait"] or (g["sent"] and now - g["sent"] < ANSWER_WAIT):
            return False
        if now - (self.hist.get(chat) or {}).get("sent", 0) < ANSWER_WAIT:
            return False  # ещё ждём ответ по более старой истории — не путать страницы
        cur = g["cursor"]
        if cur is None:
            a = self.anchors.get(chat)
            if g["blind"] < 3:
                g["blind"] += 1
                cur = ("", False, int(now))
            elif a and a[2] > since and (self.backlog_done or now - self.backlog_at > 600):
                cur = g["cursor"] = tuple(a)
                g["tries"] = 0
            else:
                g["sent"] = 0
                return False  # ждём: новых сообщений ещё не было или накопленное ещё приходит
        if cur[0]:
            if g["tries"] >= 3:  # телефон не в сети: ещё раз через полчаса
                g.update(tries=0, sent=0, rounds=g["rounds"] + 1, wait=now + 1800)
                if g["rounds"] >= 10:
                    self.close_gap(chat, "телефон не отвечает, пропуск мог остаться — загрузите историю группы заново")
                return False
            g["tries"] += 1
        g["sent"] = now
        try:
            self.client.request_history_sync(self.jid(chat), cur[0], cur[1], cur[2], ws.WA_HISTORY_PAGE)
        except Exception as e:  # noqa: BLE001 — нет связи: повторим позже
            log.warning("Запрос пропущенной истории %s: %s", chat, e)
        return True

    def gap_page(self, chat: str, oldest: tuple | None, out=say) -> None:
        g = self.gap_run.get(chat)
        if not g or not g["sent"]:
            return  # ответ на старый запрос
        g["sent"], g["tries"] = 0, 0
        if oldest is None:
            if g["cursor"] is None:
                g["blind"] = 3  # без исходного сообщения телефон не отдаёт — пойдём от самого нового полученного
            else:
                self.close_gap(chat, "телефон отдал всё, что на нём есть", out)
            return
        g["pages"] += 1
        if oldest[2] <= self.gaps[chat]:
            self.close_gap(chat, "пропусков нет" if g["pages"] == 1 else "пропуск догружен", out)
        elif g["cursor"] and g["cursor"][0] == oldest[0]:
            self.close_gap(chat, "телефон отдал всё, что на нём есть", out)
        else:
            g["cursor"] = oldest

    def apply_selection(self, chosen: list[str], out=say, gaps: bool = True) -> None:
        new = [j for j in chosen if j not in self.selected]
        gone = [j for j in self.selected if j not in chosen]
        self.selected = chosen
        since = {}  # до записи чего-либо нового: последнее сохранённое сообщение каждой группы
        if gaps and new:
            with session_scope() as db:
                for c in db.scalars(select(Channel).where(Channel.platform == PLATFORM)):
                    if (c.extra or {}).get("jid") in new:
                        since[c.extra["jid"]] = newest_saved(db, c.id)
        for j in gone:
            self.gaps.pop(j, None)
            self.gap_run.pop(j, None)
            out(f"Группа снята с наблюдения: «{self.names.get(j, j)}» (собранное остаётся в базе)")
            chat_state(j, status="снят с наблюдения")
        for j in new:
            self.selected_at[j] = time.time()
            out(f"Группа выбрана: «{self.names.get(j, j)}» — участники, история, новые сообщения")
            try:
                self.refresh_group(j)
                out(f"  участников: {self._members(j)}")
            except Exception as e:  # noqa: BLE001 — нет доступа (вышли из группы) или нет сети
                out(f"  сведения о группе не получены: {type(e).__name__}: {str(e)[:120]}")
                with session_scope() as db:
                    self.cids[j] = ensure_channel(db, j, self.names.get(j)).id
            buf = self.buffer.pop(j, [])
            if buf:
                r = write_records(j, buf, self.keywords, self.names.get(j))
                out(f"  из истории, полученной при входе: +{r['saved']} сообщ.")
                self.stats["history"] += r["saved"]
            with session_scope() as db:
                a = oldest_anchor(db, self.cids[j])
            if a and j not in self.anchors:
                self.anchors[j] = a[:3]
            if j not in self.anchors:
                out("  история появится после первого нового сообщения в группе: от него сборщик запросит переписку назад у телефона")
            self.hist.pop(j, None)
            self.open_gap(j, since.get(j))
            chat_state(j, channel_id=self.cids.get(j), status="сбор истории")

    def _members(self, chat: str) -> int:
        with session_scope() as db:
            c = db.get(Channel, self.cids.get(chat))
            return (c.participants_count or 0) if c else 0

    def history_step(self, out=say) -> None:
        """Одна страница истории за раз (не чаще WA_HISTORY_PAUSE): от самого старого сохранённого сообщения назад."""
        if time.time() < getattr(self, "next_history", 0):
            return
        since = datetime.utcnow() - timedelta(days=ws.WA_HISTORY_DAYS)
        done_all = local_get("wa_hist_done", {})
        for j in self.selected:
            if j in self.gaps:  # сначала свежий пропуск, потом более старая история
                if self.gap_step(j):
                    self.next_history = time.time() + random.uniform(ws.WA_HISTORY_PAUSE, ws.WA_HISTORY_PAUSE * 2)
                    return
                if self.gap_run.get(j, {}).get("sent"):
                    continue
            h = self.hist.setdefault(j, {"done": done_all.get(j, False), "sent": 0, "tries": 0, "last": None, "pages": 0})
            if h["done"] or (h["sent"] and time.time() - h["sent"] < 90):
                continue
            cid = self.cids.get(j)
            with session_scope() as db:
                a = oldest_anchor(db, cid) if cid else None
            a = a or ((*self.anchors[j], None) if j in self.anchors else None)
            if a is None:
                # ни одного сообщения группы ещё нет: раз в 5 минут просим историю «до текущего момента» без исходного сообщения
                # (телефон может ответить); иначе — ждём первое новое сообщение и пойдём назад от него
                if time.time() - h.get("blind", 0) >= 300:
                    h["blind"] = time.time()
                    try:
                        self.client.request_history_sync(self.jid(j), "", False, int(time.time()), ws.WA_HISTORY_PAGE)
                    except Exception as e:  # noqa: BLE001
                        log.debug("Запрос истории без якоря %s: %s", j, e)
                    self.next_history = time.time() + random.uniform(ws.WA_HISTORY_PAUSE, ws.WA_HISTORY_PAUSE * 2)
                    return
                continue
            wa_id, from_me, ts, date = a
            if (date and date < since) or (h["last"] == wa_id and h["tries"] >= 3):
                self._history_done(j, date)
                out(f"История «{self.names.get(j, j)}» загружена{f' с {date:%d.%m.%Y}' if date else ''}")
                continue
            h["tries"] = h["tries"] + 1 if h["last"] == wa_id else 1
            h["last"], h["sent"] = wa_id, time.time()
            try:
                self.client.request_history_sync(self.jid(j), wa_id, from_me, ts, ws.WA_HISTORY_PAGE)
            except Exception as e:  # noqa: BLE001 — телефон не в сети: повторим позже
                log.warning("Запрос истории %s: %s", j, e)
            self.next_history = time.time() + random.uniform(ws.WA_HISTORY_PAUSE, ws.WA_HISTORY_PAUSE * 2)
            return

    def _history_done(self, chat: str, date) -> None:
        self.hist.setdefault(chat, {})["done"] = True
        done = local_get("wa_hist_done", {})
        done[chat] = True
        local_set_safe("wa_hist_done", done)
        chat_state(chat, status="наблюдение", history_until=date)

    def reload_history(self, chat: str) -> None:
        done = local_get("wa_hist_done", {})
        done.pop(chat, None)
        local_set_safe("wa_hist_done", done)
        self.hist.pop(chat, None)
        self.open_gap(chat, int(time.time()) - ws.WA_HISTORY_DAYS * 86400)  # заново = от самого нового сообщения, вместе с серединой
        chat_state(chat, status="сбор истории")

    def on_history_page(self, chat: str, n: int, oldest: tuple | None = None, out=say) -> None:
        if self.gap_run.get(chat, {}).get("sent"):
            return self.gap_page(chat, oldest, out)
        h = self.hist.setdefault(chat, {"done": False, "sent": 0, "tries": 0, "last": None, "pages": 0})
        h["sent"], h["pages"] = 0, h.get("pages", 0) + 1
        if n == 0:
            self._history_done(chat, None)
            out(f"История «{self.names.get(chat, chat)}»: телефон больше не отдаёт — загружено всё, что на нём есть")

    def flush(self, records: list[dict]) -> int:
        by: dict[str, list[dict]] = {}
        for r in records:
            by.setdefault(r["chat"], []).append(r)
        saved = 0
        for chat, recs in by.items():
            recs.sort(key=lambda r: r.get("ts") or datetime.min)
            r = write_records(chat, recs, self.keywords, self.names.get(chat))
            self.cids[chat] = r["channel_id"]
            saved += r["saved"]
            if r["saved"]:
                last = max((x["ts"] for x in recs if x.get("ts")), default=None)
                with session_scope() as db:
                    n = db.scalar(select(func.count()).select_from(Message).where(Message.channel_id == r["channel_id"]))
                chat_state(chat, channel_id=r["channel_id"], messages=n, last_msg_at=last)
        self.stats["saved"] += saved
        return saved

    def process(self, out=say) -> None:
        from serpin_tg import ai
        with session_scope() as db:
            f = ai.run_filter(db, self.keywords)
            p = ai.process(db) if f["queued"] else None
        if f["checked"]:
            tail = f", AI: {p['processed']}" if p and p.get("processed") else (f", в очереди AI {p['queued']}" if p else "")
            out(f"{datetime.now():%H:%M:%S} WhatsApp: новых {f['checked']}: к AI {f['queued']}, отсеяно {f['skipped']}{tail}")

    def fetch_media(self, limit: int | None = None) -> int:
        """Фото, видео и файлы — только из сообщений с признаками (как у Telegram)."""
        from serpin_tg import media
        if not settings.MEDIA_DOWNLOAD:
            return 0
        from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message as E2E
        media.retry_uploads(PLATFORM)
        with session_scope() as db:
            rows = media.pending(db, limit or settings.MEDIA_PER_RUN, platform=PLATFORM)
        n = 0
        for mid, *_ in rows:
            with session_scope() as db:
                m = db.get(Message, mid)
                ref, ex = (m.extra or {}).get("wa_media"), dict(m.extra or {})
            info = ex.get("file") or {}
            if not ref:
                with session_scope() as db:
                    media.mark(db, mid, {"skipped": "нет ключей вложения"})
                continue
            if (info.get("size") or 0) > settings.MEDIA_MAX_MB * 1024 * 1024:
                with session_scope() as db:
                    media.mark(db, mid, {"skipped": f"больше {settings.MEDIA_MAX_MB} МБ"})
                continue
            try:
                data = self.client.download_any(E2E.FromString(base64.b64decode(ref)))
            except Exception as e:  # noqa: BLE001 — ссылка устарела (WhatsApp хранит файлы недолго) или нет сети
                with session_scope() as db:
                    media.mark(db, mid, {"error": f"{type(e).__name__}: {str(e)[:150]}"})
                continue
            mime = info.get("mime") or "application/octet-stream"
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "video/mp4": ".mp4", "application/pdf": ".pdf"}.get(mime.split(";")[0], "")
            media.store(mid, data, ext, mime.split(";")[0], info.get("file_name"))
            n += 1
        return n

    def extras(self, out=say) -> None:
        from serpin_tg import alerts, mirror
        mirror.tick(out)
        try:
            with session_scope() as db:
                k = alerts.run(db)
            if k:
                out(f"{datetime.now():%H:%M:%S} новых уведомлений: {k}")
        except Exception as e:  # noqa: BLE001
            log.warning("Уведомления: %s", e)
        if settings.SITES_CHECK:
            from serpin_tg import sites
            try:
                with session_scope() as db:
                    sites.run(db)
            except Exception as e:  # noqa: BLE001
                log.warning("Снимки сайтов: %s", e)

    def resolve_links(self, out=say, limit: int = 15) -> int:
        """Новые ссылки-приглашения → название и число участников группы (запрос к WhatsApp без вступления)."""
        codes = invite_codes()
        todo = [k for k in codes if k not in known_links()][:limit]
        n = 0
        for code in todo:
            try:
                info = self.client.get_group_info_from_link(code)
                r = chat_row(info)
                save_link(code, {"jid": r["jid"], "title": r["title"], "participants": r["participants"], "description": r["description"]})
                n += 1
            except Exception as e:  # noqa: BLE001 — ссылка отозвана или группа удалена
                save_link(code, {"error": f"{type(e).__name__}: {str(e)[:150]}"})
            time.sleep(random.uniform(1.5, 3.0))
        if n:
            out(f"{datetime.now():%H:%M:%S} ссылки-приглашения WhatsApp распознаны: {n} (для графа связей)")
        return n

    def state(self, **extra) -> None:
        hist = {self.names.get(j, j): ("готово" if h.get("done") else f"загружается, страниц {h.get('pages', 0)}") for j, h in self.hist.items() if j in self.selected}
        for j, since in self.gaps.items():
            if j in self.selected:
                hist[self.names.get(j, j)] = f"проверяется пропуск с {datetime.fromtimestamp(since):%d.%m.%Y}, страниц {self.gap_run.get(j, {}).get('pages', 0)}"
        if self.backlog_total >= 20:
            hist = {"Накопленное без связи, все чаты": f"получено {min(self.backlog_got, self.backlog_total)} из {self.backlog_total}", **hist}
        heartbeat(status=self.status, phone=mask_phone(self.phone), selected=len(self.selected), max=ws.WA_MAX_CHATS,
                  saved=self.stats["saved"], history=self.stats["history"], history_packs=self.stats["history_packs"],
                  connected_since=self.since, history_progress=hist or None, **extra)

    def run_command(self, cmd: dict, out=say) -> tuple[bool, str]:
        name, arg = cmd["command"], (cmd.get("arg") or "").strip()
        if name == "refresh_groups":
            rows = self.refresh_groups()
            for j in self.selected:
                self.refresh_group(j)
            return True, f"групп в аккаунте: {len(rows)}"
        if name == "reload_history":
            targets = [arg] if arg else list(self.selected)
            for j in targets:
                self.reload_history(j)
            return True, "история загружается заново: " + ", ".join(self.names.get(j, j) for j in targets)
        if name == "reconnect":
            self.backoff = 5
            self.restart_client(out, delay=2)
            return True, "переподключение"
        if name == "logout":
            out("Выход из WhatsApp по команде с сайта — после него появится новый QR для входа.")
            self.client.logout()
            self.restart_client(out, delay=3)
            return True, "выход выполнен, ждём вход по новому QR"
        return False, f"неизвестная команда {name}"

    def run(self, choose=None, once: bool = False, out=say) -> dict:
        """Подключиться и наблюдать. choose(rows) -> list[jid] — интерактивный выбор после входа, если ничего не выбрано.
        once — собрать историю выбранных групп и выйти (без постоянного наблюдения)."""
        from serpin_tg.dbsync import maybe_push
        quiet_logs()
        self.selected = selected()  # история выбранных групп при подключении пишется сразу, а не в память
        self.start_client()
        tick = {"sync": 0.0, "proc": 0.0, "extras": time.time(), "groups": 0.0, "cmd": 0.0, "anchors": time.time()}
        batch: list[dict] = []
        started = time.time()
        while not self.stopping:
            try:
                kind, val = self.q.get(timeout=1)
            except queue.Empty:
                kind, val = None, None
            if kind == "rec":
                batch.append(val)
                if len(batch) < settings.WRITE_BATCH:
                    continue
            elif kind == "qr":
                self.status = "нужен вход по QR"
                publish_qr(val)
                self.state()
            elif kind == "paired":
                out("Устройство привязано. Телефон присылает недавнюю историю — это займёт до нескольких минут.")
            elif kind == "connected":
                self.status, self.backoff, self.since = "на связи", 5, datetime.utcnow().isoformat(timespec="seconds")
                publish_qr(None)
                try:
                    me = self.client.get_me()
                    self.phone = "+" + split_jid(getattr(me, "JID", None))[0]
                except Exception:  # noqa: BLE001
                    pass
                out(f"{datetime.now():%H:%M:%S} WhatsApp на связи{f': {mask_phone(self.phone)}' if self.phone else ''}")
                rows = []
                try:
                    rows = self.refresh_groups()
                    out(f"Групп в аккаунте: {len(rows)}")
                except Exception as e:  # noqa: BLE001
                    out(f"Список групп не получен: {type(e).__name__}: {str(e)[:150]}")
                tick["groups"] = time.time()
                chosen = self.selected or selected()
                self.selected = []  # все выбранные — как новые: участники, роли, история
                # короткий обрыв связи WhatsApp восполняет сам; после долгого (и при запуске) проверяем пропуск
                long_break = self.down_at is None or time.time() - self.down_at > 300
                self.down_at, self.backlog_done, self.backlog_at = None, False, time.time()
                if not chosen and choose and rows:
                    chosen = select_chats(choose(rows))
                    choose = None
                if not chosen:
                    out(f"Группы не выбраны. Выберите до {ws.WA_MAX_CHATS} на сайте (WhatsApp → «Чаты аккаунта») "
                        "или командой: py -3.11 wa.py select")
                self.apply_selection(chosen, out, gaps=long_break)
                self.state()
                try:
                    self.resolve_links(out)
                except Exception as e:  # noqa: BLE001
                    log.warning("Ссылки-приглашения: %s", e)
            elif kind == "history_pack":
                sync_kind, groups, mine, buffered = val
                self.stats["history_packs"] += 1
                names = {0: "первичная", 2: "полная", 3: "недавняя", 6: "по запросу"}
                if mine or buffered or sync_kind in (0, 2, 3):
                    out(f"{datetime.now():%H:%M:%S} история от телефона ({names.get(sync_kind, sync_kind)}): групп {groups}, "
                        f"сообщений выбранных групп {mine}{f', в памяти для остальных {buffered}' if buffered else ''}")
            elif kind == "backlog":
                self.backlog_total, self.backlog_got = val, 0
                if val >= 20:
                    out(f"{datetime.now():%H:%M:%S} WhatsApp отдаёт накопленное за время без связи (все чаты аккаунта): сообщений {val}")
            elif kind == "backlog_done":
                if self.backlog_total >= 20:
                    out(f"{datetime.now():%H:%M:%S} накопленное за время без связи получено")
                self.backlog_done, self.backlog_total = True, 0
            elif kind == "groups":
                try:
                    self.refresh_groups()
                except Exception as e:  # noqa: BLE001
                    log.warning("Список групп: %s", e)
            elif kind == "group_refresh":
                try:
                    self.refresh_group(val)
                except Exception as e:  # noqa: BLE001
                    log.warning("Группа %s: %s", val, e)
            elif kind == "history_page":
                if batch:
                    self.stats["history"] += self.flush(batch)
                    batch = []
                self.on_history_page(*val, out=out)
            elif kind == "net_down":
                self.down_at = self.down_at or time.time()
                if self.status == "на связи":
                    self.status = "нет связи — переподключается"
                    out(f"{datetime.now():%H:%M:%S} связь с WhatsApp прервалась, библиотека переподключается сама")
                    self.state()
            elif kind == "net_up":
                self.down_at = None
                if self.status != "на связи":
                    self.status = "на связи"
                    out(f"{datetime.now():%H:%M:%S} связь восстановлена")
                    self.state()
            elif kind == "logged_out" and self.reconnect_at is None:
                self.status = "вышли из аккаунта — нужен вход по QR"
                self.state(reason=val)
                out(f"{datetime.now():%H:%M:%S} WhatsApp завершил сеанс этого устройства ({val}). Сейчас появится новый QR — войдите заново "
                    "(в окне или на сайте). Выбор групп и собранное сохранены.")
                self.restart_client(out, delay=3)
            elif kind == "replaced":
                self.status = "сессия занята другим запуском"
                self.state()
                out("Эта же сессия WhatsApp запущена в другом месте (другое окно или компьютер). Этот сборщик останавливается.")
                self.stop()
            elif kind == "banned":
                self.status = "временная блокировка WhatsApp"
                self.state(reason=val)
                out(f"WhatsApp временно ограничил аккаунт ({val}). Сбор остановлен — не запускайте повторно до окончания срока.")
                self.stop()
            elif kind == "failure":
                self.status = "ошибка подключения"
                self.state(reason=val)
                out(f"Ошибка подключения WhatsApp: {val}")
            elif kind == "disconnected" and not self.stopping and val is self.client:
                if self.reconnect_at is None:  # закрылось само — переподключаемся с той же сессией
                    self.status = "отключён — переподключение"
                    self.state()
                    self.restart_client(out)
            if batch:
                self.flush(batch)
                batch = []
            now = time.time()
            if self.reconnect_at and now >= self.reconnect_at and not self.stopping:
                self.reconnect_at = None
                self.backoff = min(self.backoff * 2, 300)
                if self._own_client:
                    self.client = self._make_client()
                    self._register()
                self.start_client()
            if now - tick["cmd"] >= 5:  # команды с сайта (admin): вход, выход, список групп, история
                tick["cmd"] = now
                for cmd in take_commands():
                    try:
                        ok, res = self.run_command(cmd, out)
                    except Exception as e:  # noqa: BLE001
                        ok, res = False, f"{type(e).__name__}: {str(e)[:200]}"
                    finish_command(cmd["id"], ok, res)
                    out(f"{datetime.now():%H:%M:%S} команда с сайта «{cmd['command']}»: {res}")
            if now - tick["anchors"] >= 60:
                tick["anchors"] = now
                local_set_safe(ANCHORS, {k: list(v) for k, v in self.anchors.items()})
            if not self.connected.is_set():
                continue
            if now - tick["proc"] >= 15:
                tick["proc"] = now
                self.process(out)
            self.history_step(out)
            if now - tick["sync"] >= settings.SYNC_EVERY:
                tick["sync"] = now
                fresh = selected()
                if fresh != self.selected:
                    self.apply_selection(fresh, out)
                for j in self.selected:  # сведения о группе и снимок числа участников — раз в WA_GROUP_REFRESH_HOURS
                    if now - self.group_at.get(j, 0) >= ws.WA_GROUP_REFRESH_HOURS * 3600:
                        try:
                            self.refresh_group(j)
                        except Exception as e:  # noqa: BLE001
                            log.warning("Группа %s: %s", j, e)
                if now - tick["groups"] >= 3600:
                    tick["groups"] = now
                    try:
                        self.refresh_groups()
                    except Exception as e:  # noqa: BLE001
                        log.warning("Список групп: %s", e)
                if time.time() >= self.buffer_until and self.buffer:
                    self.buffer.clear()  # невыбранные группы в памяти не держим дольше WA_BUFFER_MINUTES
                maybe_push(lambda *_: None)
                try:
                    from serpin_tg import notify
                    sent = notify.run()
                    if sent:
                        out(f"{datetime.now():%H:%M:%S} уведомлений отправлено в Telegram-чат: {sent}")
                except Exception as e:  # noqa: BLE001
                    log.warning("Уведомления в Telegram: %s", e)
                self.state()
            if now - tick["extras"] >= 600:
                tick["extras"] = now
                got = self.fetch_media()
                if got:
                    out(f"{datetime.now():%H:%M:%S} фото и видео WhatsApp сохранено: {got}")
                self.extras(out)
                try:
                    self.resolve_links(out)
                except Exception as e:  # noqa: BLE001
                    log.warning("Ссылки-приглашения: %s", e)
            if once:
                done = self.selected and not self.gaps and all(self.hist.get(j, {}).get("done") for j in self.selected)
                if done or (not self.selected and now - started > 120) or now - started > ws.WA_ONCE_MAX_MINUTES * 60:
                    break
        local_set_safe(ANCHORS, {k: list(v) for k, v in self.anchors.items()})
        self.process(out)
        maybe_push(say)
        if self.status == "на связи":
            self.status = "остановлен"
        self.state()
        return {"saved": self.stats["saved"], "history": self.stats["history"], "selected": len(self.selected)}

    def stop(self) -> None:
        self.stopping = True
        try:
            self.client.stop()
        except Exception:  # noqa: BLE001
            pass

    def logout(self) -> None:
        self.client.logout()
