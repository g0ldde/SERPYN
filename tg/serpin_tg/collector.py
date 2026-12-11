"""Сборщик Telegram (Telethon): вход, история чатов, участники, закреп, наблюдение за новыми сообщениями, правками и удалениями.

Аккаунт ничего не пишет. Вступает только в чаты из очереди (сайт или найденные ссылки, control.py) — с паузами и дневным лимитом.
"""
import asyncio
import getpass
import logging
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from telethon import TelegramClient, events
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetFullChannelRequest, JoinChannelRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, GetFullChatRequest, ImportChatInviteRequest
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.types import Channel as TgChannel, ChannelParticipantsAdmins, Chat as TgChat, MessageService, User

from serpin_tg import ai, control, mapping
from serpin_tg.db import session_scope
from serpin_tg.detector import load_keywords
from serpin_tg.models import Channel
from serpin_tg.settings import settings
from serpin_tg.store import Store, last_message_id

log = logging.getLogger("serpin.collector")
ACCESS_ERRORS = (tg_errors.ChatAdminRequiredError, tg_errors.ChannelPrivateError, tg_errors.UserNotParticipantError)


def naive(dt: datetime | None) -> datetime | None:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt else None


def normalize_phone(raw: str) -> str:
    """«8 707…», «7707…», «707…» → «+7707…»: без кода страны Telegram отвечает PhoneNumberInvalid."""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == 10:
        digits = "7" + digits
    elif len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return "+" + digits


def say(*a) -> None:
    print(*a, flush=True)


class Collector:
    def __init__(self, client: TelegramClient | None = None):
        self.client = client or TelegramClient(str(settings.path(settings.TG_SESSION)), int(settings.TG_API_ID or 0), settings.TG_API_HASH)

    # ── Вход ───────────────────────────────────────────────────────────────
    async def connect(self) -> bool:
        await self.client.connect()
        return await self.client.is_user_authorized()

    async def login(self, qr: bool = False) -> str:
        if await self.connect():
            me = await self.client.get_me()
            return f"Уже выполнен вход: {mapping.entity_title(me)} (@{me.username or '—'})"
        if qr:
            import qrcode
            login = await self.client.qr_login()
            while True:
                say("\nTelegram на телефоне → Настройки → Устройства → Подключить устройство → наведите камеру:\n")
                code = qrcode.QRCode(border=1)
                code.add_data(login.url)
                code.print_ascii(invert=True)
                try:
                    await login.wait(timeout=60)
                    break
                except asyncio.TimeoutError:
                    await login.recreate()
                except tg_errors.SessionPasswordNeededError:
                    await self.client.sign_in(password=getpass.getpass("Облачный пароль Telegram: "))
                    break
        else:
            await self.client.start(phone=lambda: normalize_phone(input("Номер телефона мониторинга (+7…): ")),
                                    code_callback=lambda: input("Код из Telegram: ").strip(),
                                    password=lambda: getpass.getpass("Облачный пароль Telegram (ввод не отображается): "))
        me = await self.client.get_me()
        return f"Вход выполнен: {mapping.entity_title(me)} (@{me.username or '—'}). Сессия: {settings.TG_SESSION}.session — никому не передавайте."

    async def login_site(self) -> str:
        """Вход по QR через сайт: QR — в окне сборщика и на сайте (Очередь сбора, видит admin); код обновляется сам.
        Если на аккаунте облачный пароль — его вводят только в окне сборщика (на сайт пароль не передаётся)."""
        import base64
        import qrcode
        import qrcode.image.svg
        login = await self.client.qr_login()
        say("\nВход в Telegram: телефон → Настройки → Устройства → Подключить устройство → наведите камеру на QR (здесь или на сайте).")
        while True:
            svg = qrcode.make(login.url, image_factory=qrcode.image.svg.SvgPathImage).to_string()
            uri = "data:image/svg+xml;base64," + base64.b64encode(svg).decode()
            await asyncio.to_thread(control.publish_login, "telegram", uri, getattr(login, "expires", None))
            await asyncio.to_thread(control.heartbeat, mode="нужен вход по QR")
            code = qrcode.QRCode(border=1)
            code.add_data(login.url)
            code.print_ascii(invert=True)
            try:
                await login.wait(timeout=45)
                break
            except asyncio.TimeoutError:
                await login.recreate()
            except tg_errors.SessionPasswordNeededError:
                await asyncio.to_thread(control.publish_login, "telegram", None, None)
                await asyncio.to_thread(control.heartbeat, mode="нужен облачный пароль — введите в окне сборщика")
                await self.client.sign_in(password=getpass.getpass("Облачный пароль Telegram (ввод не отображается): "))
                break
        await asyncio.to_thread(control.publish_login, "telegram", None, None)
        me = await self.client.get_me()
        await asyncio.to_thread(control.heartbeat, mode="вход выполнен")
        return f"Вход выполнен: {mapping.entity_title(me)} (@{me.username or '—'})"

    async def flood(self, e: tg_errors.FloodWaitError) -> None:
        say(f"Telegram просит паузу {e.seconds} с (FloodWait), ждём…")
        await asyncio.sleep(e.seconds + 5)

    # ── Чаты ───────────────────────────────────────────────────────────────
    async def dialogs(self, only: list[str] | None = None, include_private: bool | None = None) -> list[tuple]:
        include_private = settings.INCLUDE_PRIVATE if include_private is None else include_private
        wanted = {x.lstrip("@").lower() for x in only or []}
        out = []
        async for d in self.client.iter_dialogs():
            kind = mapping.dialog_type(d.entity)
            if kind is None or (kind == "private" and not include_private):
                continue
            keys = {str(d.entity.id), (getattr(d.entity, "username", None) or "").lower(), mapping.entity_title(d.entity).lower()}
            if wanted and not keys & wanted:
                continue
            out.append((d.entity, kind))
        return out

    async def full_info(self, entity) -> dict:
        """Описание, участники, онлайн, закреп, связанное обсуждение и прочие сведения о чате."""
        for _ in range(2):
            try:
                if isinstance(entity, TgChannel):
                    res = await self.client(GetFullChannelRequest(entity))
                elif isinstance(entity, TgChat):
                    res = await self.client(GetFullChatRequest(entity.id))
                else:
                    return {}
                full = res.full_chat
                linked = getattr(full, "linked_chat_id", None)
                linked_chat = next((c for c in getattr(res, "chats", []) if c.id == linked), None) if linked else None
                return {"about": full.about or None, "count": getattr(full, "participants_count", None),
                        "online": getattr(full, "online_count", None), "pinned": getattr(full, "pinned_msg_id", None),
                        "extra": mapping.channel_extra(entity, full), "linked": linked_chat}
            except ACCESS_ERRORS:
                return {"extra": mapping.channel_extra(entity)}
            except tg_errors.FloodWaitError as e:
                await self.flood(e)
        return {}

    async def members(self, entity, channel_id: int, kind: str, full: bool) -> int:
        """Админы — всегда (роль важна для анализа). Полный список — для групп, если COLLECT_MEMBERS."""
        found = []
        try:
            async for u in self.client.iter_participants(entity, filter=ChannelParticipantsAdmins()):
                found.append(u)
            if full and kind in ("group", "supergroup"):
                async for u in self.client.iter_participants(entity, limit=settings.MEMBERS_LIMIT):
                    found.append(u)
        except ACCESS_ERRORS:
            pass
        except tg_errors.FloodWaitError as e:
            await self.flood(e)
        bios = {}
        for u in found[:20]:  # «о себе» — только у админов (отдельный запрос на каждого)
            if isinstance(u, User) and not u.bot and u.id not in bios and mapping.participant_role(getattr(u, "participant", None)) != "member":
                try:
                    bios[u.id] = (await self.client(GetFullUserRequest(u))).full_user.about
                except tg_errors.FloodWaitError as e:
                    await self.flood(e)
                    break
                except tg_errors.RPCError:
                    pass
        with session_scope() as db:
            st = Store(db, [])
            for u in found:
                if isinstance(u, User):
                    st.member(channel_id, st.person(**mapping.person_fields(u), bio=bios.get(u.id)),
                              mapping.participant_role(getattr(u, "participant", None)))
                    db.flush()
        return len(found)

    # ── Сообщения ──────────────────────────────────────────────────────────
    def save(self, st: Store, channel: Channel, msg) -> None:
        sender = msg.sender if isinstance(getattr(msg, "sender", None), User) else None
        sender_id = st.person(**mapping.person_fields(sender)) if sender else None
        base = {"channel_tg_id": channel.tg_id, "channel": channel.username or channel.title, "tg_message_id": msg.id, "date": naive(msg.date),
                "sender_tg_id": sender.id if sender else None, "sender_username": sender.username if sender else None,
                "reply_to_msg_id": mapping.reply_to_id(msg)}
        if isinstance(msg, MessageService):
            info = mapping.service_info(msg.action)
            if info:
                action, targets = info
                st.message(channel, tg_message_id=msg.id, date=naive(msg.date), sender_id=sender_id, service_action=action,
                           service_target=", ".join(map(str, targets)) or None, reply_to_msg_id=base["reply_to_msg_id"],
                           archive={**base, "service_action": action, "service_target_ids": targets})
            return
        fwd = None
        if msg.fwd_from is not None:
            fwd = msg.fwd_from.from_name or (str(msg.fwd_from.from_id.channel_id) if hasattr(msg.fwd_from.from_id, "channel_id") else None)
        extra, buttons = mapping.message_extra(msg), mapping.button_list(msg)
        st.message(channel, tg_message_id=msg.id, date=naive(msg.date), text=msg.message or "", sender_id=sender_id, views=msg.views,
                   forwards=msg.forwards, fwd_from=fwd, buttons=buttons or None, post_author=msg.post_author,
                   reply_to_msg_id=base["reply_to_msg_id"], extra=extra or None,
                   archive={**base, "text": msg.message or "", "views": msg.views, "forwards": msg.forwards, "fwd_from": fwd,
                            "buttons": buttons, "extra": extra})

    def write(self, channel_id: int, batch: list, keywords: list[dict]) -> int:
        from serpin_tg import archive
        with session_scope() as db:
            channel = db.get(Channel, channel_id)
            st = Store(db, keywords)
            for msg in batch:
                self.save(st, channel, msg)
            st.finish()
            records = st.archive
        archive.append_many("telegram_messages", records)  # после коммита: архив не опережает БД
        return st.saved

    async def history(self, entity, channel_id: int, keywords: list[dict], days: int, limit: int) -> int:
        with session_scope() as db:
            last = last_message_id(db, channel_id)
        since = datetime.now(timezone.utc) - timedelta(days=days)
        saved, batch = 0, []
        try:
            async for msg in self.client.iter_messages(entity, limit=None if last else limit, min_id=last):
                if msg.date < since:  # глубина истории соблюдается всегда, не только при первом сборе
                    break
                batch.append(msg)
                if len(batch) >= settings.WRITE_BATCH:
                    saved += self.write(channel_id, batch, keywords)
                    batch = []
        except ACCESS_ERRORS:
            pass
        except tg_errors.FloodWaitError as e:
            await self.flood(e)  # уже собранное сохраним, остальное возьмёт следующий проход
        if batch:
            saved += self.write(channel_id, batch, keywords)
        return saved

    async def pinned(self, entity, channel_id: int, pinned_id: int | None, keywords: list[dict]) -> int:
        """Закреп сохраняется, даже если он старше глубины истории: это лучший контекст чата."""
        if not pinned_id:
            return 0
        with session_scope() as db:
            if Store(db, []).known(channel_id, pinned_id):
                return 0
        try:
            msg = await self.client.get_messages(entity, ids=pinned_id)
        except (tg_errors.RPCError, ValueError):
            return 0
        return self.write(channel_id, [msg], keywords) if msg is not None else 0

    async def collect_chat(self, entity, kind: str, keywords: list[dict], days: int, limit: int, members: bool) -> dict:
        info = await self.full_info(entity)
        with session_scope() as db:
            c = Store(db, []).channel(tg_id=entity.id, username=getattr(entity, "username", None), title=mapping.entity_title(entity),
                                      type=kind, description=info.get("about"), participants=info.get("count"),
                                      pinned_msg_id=info.get("pinned"), extra=info.get("extra"))
            cid = c.id
        people = await self.members(entity, cid, kind, members)
        saved = await self.history(entity, cid, keywords, days, limit)
        saved += await self.pinned(entity, cid, info.get("pinned"), keywords)
        with session_scope() as db:
            Store(db, []).snapshot(cid, info.get("count"), info.get("online"), last_message_id(db, cid) or None)
            Store(db, []).channel_city(cid)
            f = ai.run_filter(db, keywords)  # обработка сразу, не дожидаясь конца всего прохода
        linked = info.get("linked")
        if linked is not None and getattr(linked, "left", False) and getattr(linked, "username", None) and control.enabled():
            try:  # комментарии канала живут в связанной группе — её тоже в очередь
                await asyncio.to_thread(control.add, f"https://t.me/{linked.username}", 2, "found",
                                        f"Обсуждение (комментарии) канала «{mapping.entity_title(entity)}»", settings.AUTO_JOIN_FOUND, cid)
            except Exception:  # noqa: BLE001
                log.warning("Не удалось добавить обсуждение в очередь", exc_info=True)
        return {"saved": saved, "people": people, "channel_id": cid, **f}

    # ── Вступление в чаты из очереди ───────────────────────────────────────
    async def join(self, target: str):
        """→ (статус, чат или None, пояснение). Статусы как в chat_queue: joined | requested | failed | approved (повторить позже)."""
        try:
            if target.startswith("+"):
                h = target[1:]
                invite = await self.client(CheckChatInviteRequest(h))
                if isinstance(invite, (tl.ChatInviteAlready, tl.ChatInvitePeek)):
                    return "joined", invite.chat, "аккаунт уже в чате"
                upd = await self.client(ImportChatInviteRequest(h))
                return "joined", upd.chats[0], None
            ent = await self.client.get_entity(target)
            if isinstance(ent, User):
                return "failed", None, "это пользователь или бот, а не чат"
            if isinstance(ent, TgChannel) and not ent.left:
                return "joined", ent, "аккаунт уже в чате"
            await self.client(JoinChannelRequest(ent))
            return "joined", await self.client.get_entity(ent.id), None
        except tg_errors.FloodWaitError as e:
            self.join_resume_at = datetime.now() + timedelta(seconds=e.seconds + 30)
            return "approved", None, f"Telegram просит паузу {e.seconds} с — повтор позже"
        except tg_errors.InviteRequestSentError:
            return "requested", None, "заявка на вступление отправлена, ждёт одобрения админа чата"
        except tg_errors.UserAlreadyParticipantError:
            return "joined", None, "аккаунт уже в чате"
        except (tg_errors.InviteHashExpiredError, tg_errors.InviteHashInvalidError):
            return "failed", None, "ссылка-приглашение недействительна или истекла"
        except (tg_errors.UsernameNotOccupiedError, tg_errors.UsernameInvalidError, ValueError):
            return "failed", None, "такого чата нет"
        except tg_errors.ChannelsTooMuchError:
            return "failed", None, "аккаунт уже состоит в максимальном числе чатов"
        except (tg_errors.ChannelPrivateError, tg_errors.ChannelInvalidError):
            return "failed", None, "чат закрыт или аккаунт в нём заблокирован"
        except tg_errors.RPCError as e:
            return "failed", None, f"{type(e).__name__}: {str(e)[:200]}"

    @staticmethod
    async def _mark(*a, **kw) -> bool:
        """Отметка в очереди на сервере. Обрыв связи не должен ронять сборщик."""
        try:
            await asyncio.to_thread(control.mark, *a, **kw)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("Отметка в очереди не записана: %s", e)
            return False

    async def process_joins(self, keywords: list[dict], max_joins: int) -> int:
        """Одобренные чаты из очереди: вступить → сразу собрать. Паузы и дневной лимит; при FloodWait чат остаётся в очереди."""
        if not (settings.AUTO_JOIN and control.enabled()) or datetime.now() < getattr(self, "join_resume_at", datetime.min):
            return 0
        try:
            await asyncio.to_thread(control.unstick)
            left = settings.JOIN_MAX_PER_DAY - await asyncio.to_thread(control.joins_today)
            rows = await asyncio.to_thread(control.approved, max(0, min(left, max_joins))) if left > 0 else []
        except Exception as e:  # noqa: BLE001 — нет сети: очередь подождёт
            log.warning("Очередь недоступна: %s", e)
            return 0
        done = 0
        for n, row in enumerate(rows):
            if n:
                await asyncio.sleep(random.uniform(settings.JOIN_PAUSE, settings.JOIN_PAUSE * 2))
            if not await self._mark(row["id"], "joining"):
                break  # сервер пропал: без отметки не вступаем, чат останется в очереди
            status, chat, note = await self.join(row["target"])
            if status == "approved":  # FloodWait: вернуть в очередь и остановиться
                await self._mark(row["id"], "approved", note)
                say(f"Очередь: {row['target']} — {note}")
                break
            title = mapping.entity_title(chat) if chat is not None else None
            await self._mark(row["id"], status, note, channel_tg_id=getattr(chat, "id", None), title=title)
            say(f"Очередь: {row['target']} → {status}{' «' + title + '»' if title else ''}{' (' + note + ')' if note else ''}")
            if status == "joined":
                done += 1
                kind = mapping.dialog_type(chat) if chat is not None else None
                if kind:
                    r = await self.collect_chat(chat, kind, keywords, settings.HISTORY_DAYS, settings.HISTORY_LIMIT, settings.COLLECT_MEMBERS)
                    if hasattr(self, "known"):
                        self.known[chat.id] = r["channel_id"]
                    say(f"  собрано: +{r['saved']} сообщ., людей {r['people']}")
        return done

    async def collect(self, only=None, days=None, limit=None, members=None, include_private=None) -> dict:
        days, limit = days or settings.HISTORY_DAYS, limit or settings.HISTORY_LIMIT
        members = settings.COLLECT_MEMBERS if members is None else members
        with session_scope() as db:
            keywords = load_keywords(db)
        if not only:
            joined = await self.process_joins(keywords, settings.JOIN_PER_COLLECT)
            if joined:
                say(f"Вступлений из очереди: {joined}")
        targets = await self.dialogs(only, include_private)
        prefs = await asyncio.to_thread(control.chat_settings)
        with session_scope() as db:
            ids = dict(db.execute(select(Channel.tg_id, Channel.id)).all())

        def pref(entity) -> tuple[int, bool]:
            return prefs.get(ids.get(entity.id), (2, True))

        paused = [e for e, _ in targets if not pref(e)[1]]
        targets = sorted([x for x in targets if pref(x[0])[1]], key=lambda x: pref(x[0])[0])  # приоритет 1 — первым
        await asyncio.to_thread(control.heartbeat, mode="collect", chats=len(targets), paused=len(paused))
        say(f"Чатов: {len(targets)}{f' (на паузе {len(paused)})' if paused else ''} · история до {limit} сообщений, "
            f"не старше {days} дн. · участники: {'да' if members else 'только админы'}")
        total = {"saved": 0, "queued": 0, "skipped": 0}
        for i, (entity, kind) in enumerate(targets, 1):
            started = datetime.now()
            try:
                r = await self.collect_chat(entity, kind, keywords, days, limit, members)
            except Exception as e:  # один чат не должен останавливать проход
                log.exception("Ошибка чата")
                say(f"[{i}/{len(targets)}] «{mapping.entity_title(entity)}»: ошибка {type(e).__name__}: {str(e)[:120]}")
                continue
            for k in total:
                total[k] += r.get(k, 0)
            say(f"[{i}/{len(targets)}] {kind} «{mapping.entity_title(entity)}»: +{r['saved']} сообщ., к AI {r['queued']}, "
                f"отсеяно {r['skipped']}, людей {r['people']} · {(datetime.now() - started).total_seconds():.0f} с")
            await asyncio.sleep(random.uniform(settings.PAUSE_BETWEEN_CHATS, settings.PAUSE_BETWEEN_CHATS * 2))
        with session_scope() as db:
            total["ai"] = ai.process(db)
        total["media"] = await self.fetch_media()
        if total["media"]:
            say(f"Фото и видео из сообщений с признаками: {total['media']}")
        from serpin_tg.dbsync import maybe_push
        maybe_push(say)
        await self.extras(say)
        found = await asyncio.to_thread(control.push_found)
        if found:
            say(f"Найденных ссылок на чаты отправлено в очередь: {found}")
        await asyncio.to_thread(control.heartbeat, mode="collect завершён", saved=total["saved"])
        return total

    # ── Материалы, уведомления, сайты ──────────────────────────────────────
    async def fetch_media(self, limit: int | None = None) -> int:
        """Скачивает фото и видео сообщений с признаками (media.py). Возвращает, сколько сохранено."""
        if not settings.MEDIA_DOWNLOAD:
            return 0
        from serpin_tg import media
        await asyncio.to_thread(media.retry_uploads, "telegram")
        with session_scope() as db:
            rows = media.pending(db, limit or settings.MEDIA_PER_RUN)
        if not rows:
            return 0
        ents = {e.id: e for e, _ in await self.dialogs(include_private=False)}
        saved = 0
        for mid, tg_id, _kind, tg_msg_id, _mk in rows:
            ent = ents.get(tg_id)
            try:
                if ent is None:
                    raise LookupError("аккаунт больше не состоит в чате")
                msg = await self.client.get_messages(ent, ids=tg_msg_id)
                if msg is None or msg.media is None or msg.file is None:
                    raise LookupError("сообщение или вложение удалено")
                size = msg.file.size or 0
                if size > settings.MEDIA_MAX_MB * 1024 * 1024:
                    raise LookupError(f"файл больше {settings.MEDIA_MAX_MB} МБ ({size // 1048576} МБ)")
                data = await self.client.download_media(msg, file=bytes)
                if not data:
                    raise LookupError("файл не скачался")
                mime = msg.file.mime_type or ("image/jpeg" if msg.photo else "application/octet-stream")
                await asyncio.to_thread(media.store, mid, data, msg.file.ext or "", mime, msg.file.name)
                saved += 1
            except tg_errors.FloodWaitError as e:
                await self.flood(e)
                break
            except Exception as e:  # noqa: BLE001 — отмечаем, чтобы не пытаться бесконечно
                with session_scope() as db:
                    media.mark(db, mid, {"skip": str(e)[:200]})
            await asyncio.sleep(random.uniform(1, 2))
        return saved

    async def extras(self, out=say, sites: bool = True) -> None:
        """Правила раннего предупреждения и, если пора, снимки сайтов. Сеть может быть недоступна — сбор не страдает."""
        from serpin_tg import alerts, mirror
        await asyncio.to_thread(mirror.tick, out)
        with session_scope() as db:
            n = await asyncio.to_thread(alerts.run, db)
        if n:
            out(f"Новых уведомлений: {n}")
        from serpin_tg import notify
        sent = await asyncio.to_thread(notify.run)
        if sent:
            out(f"Отправлено в Telegram-чат: {sent}")
        if sites and settings.SITES_CHECK:
            from serpin_tg import sites as site_mod
            try:
                with session_scope() as db:
                    r = await asyncio.to_thread(site_mod.run, db)
                if r.get("checked"):
                    out(f"Сайты: проверено {r['checked']}, изменились {r['changed']}, без ответа {r['errors']}")
            except Exception as e:  # noqa: BLE001
                log.warning("Снимки сайтов: %s", e)

    # ── Наблюдение ─────────────────────────────────────────────────────────
    async def watch(self, tick: float = 5.0) -> None:
        """Новые сообщения, правки и удаления пишутся сразу; фильтр и AI — каждые tick секунд;
        очередь вступлений — раз в QUEUE_CHECK_EVERY; отправка на сервер и настройки чатов — раз в SYNC_EVERY."""
        with session_scope() as db:
            keywords = load_keywords(db)
            self.known = dict(db.execute(select(Channel.tg_id, Channel.id)).all())
        known = self.known
        prefs = await asyncio.to_thread(control.chat_settings)

        def paused(cid) -> bool:
            return cid is not None and not prefs.get(cid, (2, True))[1]

        async def handle(msg, chat) -> None:
            cid = known.get(getattr(chat, "id", None))
            if paused(cid):
                return
            if cid is None:
                kind = mapping.dialog_type(chat)
                if kind is None or (kind == "private" and not settings.INCLUDE_PRIVATE):
                    return
                r = await self.collect_chat(chat, kind, keywords, settings.HISTORY_DAYS, settings.HISTORY_LIMIT, settings.COLLECT_MEMBERS)
                known[chat.id] = r["channel_id"]
                say(f"{datetime.now():%H:%M:%S} новый чат «{mapping.entity_title(chat)}»: +{r['saved']} сообщ.")
                return
            await msg.get_sender()
            self.write(cid, [msg], keywords)

        @self.client.on(events.NewMessage())
        async def on_message(event):
            try:
                await handle(event.message, await event.get_chat())
            except Exception:
                log.exception("Ошибка нового сообщения")

        @self.client.on(events.ChatAction())
        async def on_action(event):
            try:
                if event.action_message is not None:
                    await handle(event.action_message, await event.get_chat())
            except Exception:
                log.exception("Ошибка служебного сообщения")

        @self.client.on(events.MessageEdited())
        async def on_edit(event):
            try:
                cid = known.get(getattr(await event.get_chat(), "id", None))
                if cid is None or paused(cid):
                    return
                m = event.message
                with session_scope() as db:
                    changed = Store(db, []).edit(cid, m.id, m.message or "", mapping.message_extra(m),
                                                 m.edit_date.isoformat() if m.edit_date else None)
                if changed:
                    say(f"{datetime.now():%H:%M:%S} правка сообщения {m.id}")
            except Exception:
                log.exception("Ошибка правки")

        @self.client.on(events.MessageDeleted())
        async def on_delete(event):
            try:
                cid = None
                if event.chat_id is not None:  # у обычных групп Telegram чат не сообщает
                    cid = known.get(getattr(await event.get_chat(), "id", None))
                    if cid is None:
                        return
                with session_scope() as db:
                    n = Store(db, []).mark_deleted(cid, list(event.deleted_ids))
                if n:
                    say(f"{datetime.now():%H:%M:%S} удалено в Telegram: {n} (в базе помечены, не стёрты)")
            except Exception:
                log.exception("Ошибка удаления")

        from serpin_tg.dbsync import maybe_push
        say("Наблюдение: новые сообщения, правки и удаления сохраняются сразу; очередь чатов — с сайта. Остановка: Ctrl+C")
        last_sync = last_queue = last_extras = datetime.min
        ai_task = None
        while True:
            await asyncio.sleep(tick)
            now = datetime.now()
            if (now - last_queue).total_seconds() >= max(settings.QUEUE_CHECK_EVERY, 5):
                last_queue = now
                if ai_task is None or ai_task.done():  # кнопка «Отправить на анализ»: в отдельном потоке, сбор не ждёт
                    cmd = await asyncio.to_thread(control.take_ai)
                    if cmd:
                        from serpin_tg import analyze

                        def update(cid=cmd["id"], **f):
                            if f.get("result"):
                                say(f"{datetime.now():%H:%M:%S} анализ очереди: {f['result']}")
                            control.update_ai(cid, **f)
                        ai_task = asyncio.create_task(asyncio.to_thread(analyze.job, cmd["max_messages"], update))
                # по одному: следующее вступление — не раньше JOIN_PAUSE
                if now >= getattr(self, "next_join_at", datetime.min) and await self.process_joins(keywords, 1):
                    self.next_join_at = datetime.now() + timedelta(seconds=random.uniform(settings.JOIN_PAUSE, settings.JOIN_PAUSE * 2))
            if (now - last_sync).total_seconds() >= settings.SYNC_EVERY:
                last_sync = now
                await asyncio.to_thread(maybe_push, lambda *_: None)  # тихо: не засоряем вывод каждую минуту
                await asyncio.to_thread(control.push_found)
                from serpin_tg import notify
                n = await asyncio.to_thread(notify.run)
                if n:
                    say(f"{datetime.now():%H:%M:%S} уведомлений отправлено в Telegram-чат: {n}")
                fresh = await asyncio.to_thread(control.chat_settings)
                prefs.clear()
                prefs.update(fresh)
                await asyncio.to_thread(control.publish_ai_state)
                await asyncio.to_thread(control.heartbeat, mode="watch", chats=len(known), paused=sum(1 for v in prefs.values() if not v[1]))
                if (now - last_extras).total_seconds() >= 600:  # уведомления, медиа, сайты — раз в 10 минут
                    last_extras = now
                    got = await self.fetch_media()
                    if got:
                        say(f"{datetime.now():%H:%M:%S} фото и видео сохранено: {got}")
                    await self.extras(lambda m: say(f"{datetime.now():%H:%M:%S} {m}"))
            with session_scope() as db:
                f = ai.run_filter(db, keywords)
                p = ai.process(db) if f["queued"] else None
            if f["checked"]:
                tail = f", AI: {p['processed']}" if p and p.get("processed") else (f", в очереди AI {p['queued']}" if p else "")
                say(f"{datetime.now():%H:%M:%S} новых {f['checked']}: к AI {f['queued']}, отсеяно {f['skipped']}{tail}")
