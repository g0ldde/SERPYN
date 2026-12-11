"""Управление сбором с сайта: очередь чатов на вступление, приоритеты и пауза чатов, отметка «сборщик на связи».

Таблицы chat_queue, chat_settings, worker_state живут только на сервере (их пишет сайт, правила — webaccess.py).
Сборщик читает и обновляет их напрямую. Нет сервера или нет сети — сбор идёт как обычно, без очереди и приоритетов.
"""
import json
import logging
import time
from datetime import datetime

from sqlalchemy import select, text

from serpin_tg.db import session_scope
from serpin_tg.models import JoinQueue, SyncState
from serpin_tg.settings import settings

log = logging.getLogger("serpin.control")
FOUND_MARK = "found_pushed_id"  # до какого id локальной join_queue найденные ссылки уже отправлены в chat_queue


def enabled() -> bool:
    return bool(settings.server_url and settings.server_url.startswith("postgresql") and settings.server_schema)


def _t(name: str) -> str:
    return f'"{settings.server_schema}".{name}'


def _eng():
    from serpin_tg.dbsync import server_engine
    return server_engine()


def normalize_target(link: str) -> str | None:
    """t.me/name, @name, name → @name; t.me/+hash, t.me/joinchat/hash → +hash. Иначе None."""
    import re
    s = (link or "").strip()
    m = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/(?:joinchat/|\+)([\w-]{8,})/?$", s, re.I)
    if m:
        return "+" + m.group(1)
    m = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,31})(?:/\d+)?/?(?:\?.*)?$", s, re.I) or \
        re.match(r"^@?([A-Za-z][A-Za-z0-9_]{3,31})$", s)
    if m and m.group(1).lower() not in ("joinchat", "addstickers", "share", "proxy", "socks", "addlist", "c"):
        return "@" + m.group(1).lower()
    return None


def chat_settings() -> dict[int, tuple[int, bool]]:
    """channel_id → (приоритет 1–3, собирать ли). Нет связи — последние известные: чат на паузе так и остаётся на паузе."""
    if not enabled():
        return {}
    from serpin_tg import mirror
    try:
        with _eng().connect() as c:
            got = {cid: (p, e) for cid, p, e in c.execute(text(f"select channel_id, priority, enabled from {_t('chat_settings')}"))}
    except Exception as e:  # noqa: BLE001
        log.warning("Настройки чатов недоступны, действуют последние известные: %s", e)
        return {int(k): (p, bool(on)) for k, (p, on) in mirror.get("chat_settings", {}).items()}
    if not got and mirror.get("server") not in (None, mirror.server_id()):  # новый, ещё не восстановленный сервер: паузы не сбрасываем
        return {int(k): (p, bool(on)) for k, (p, on) in mirror.get("chat_settings", {}).items()}
    mirror.put("chat_settings", {str(k): list(v) for k, v in got.items()})
    return got


STUCK_MINUTES, STUCK_ATTEMPTS = 15, 5


def unstick() -> int:
    """Чаты, застрявшие в «вступаю» (обрыв связи или перезапуск посередине), — обратно в очередь.
    Повторное вступление безопасно: если аккаунт уже в чате, Telegram так и ответит."""
    with _eng().begin() as c:
        return c.execute(text(
            f"update {_t('chat_queue')} set status = case when attempts >= {STUCK_ATTEMPTS} then 'failed' else 'approved' end, "
            f"error = case when attempts >= {STUCK_ATTEMPTS} then 'не удалось завершить вступление' else 'прервано, повтор' end, updated_at = now() "
            f"where status = 'joining' and updated_at < now() - interval '{STUCK_MINUTES} minutes'")).rowcount


def approved(limit: int = 5) -> list[dict]:
    with _eng().connect() as c:
        return [dict(r) for r in c.execute(text(
            f"select id, target, link, priority, attempts from {_t('chat_queue')} where status = 'approved' "
            "order by priority, created_at limit :n"), {"n": limit}).mappings()]


def joins_today() -> int:
    with _eng().connect() as c:
        return c.execute(text(f"select count(*) from {_t('chat_queue')} where status in ('joined', 'requested', 'joining') "
                              "and coalesce(done_at, updated_at) >= date_trunc('day', now())")).scalar() or 0


def mark(qid: int, status: str, error: str | None = None, **fields) -> None:
    sets = ["status = :status", "error = :error", "updated_at = now()"]
    params = {"id": qid, "status": status, "error": (error or None) and error[:500]}
    if status == "joining":
        sets.append("attempts = attempts + 1")
    if status in ("joined", "requested", "failed"):
        sets.append("done_at = now()")
    for k in ("channel_tg_id", "title"):
        if fields.get(k) is not None:
            sets.append(f"{k} = :{k}")
            params[k] = fields[k]
    with _eng().begin() as c:
        c.execute(text(f"update {_t('chat_queue')} set {', '.join(sets)} where id = :id"), params)


def add(link: str, priority: int = 2, source: str = "manual", reason: str | None = None, approve: bool = True,
        found_in: int | None = None) -> tuple[str, bool]:
    """Добавить чат в очередь. Возвращает (цель, добавлен ли новый)."""
    target = normalize_target(link)
    if not target:
        raise ValueError(f"Не похоже на ссылку на чат Telegram: {link}")
    with _eng().begin() as c:
        r = c.execute(text(
            f"insert into {_t('chat_queue')} (target, link, source, reason, priority, status, found_in_channel_id, requested_by) "
            "values (:t, :l, :s, :r, :p, :st, :f, 'сборщик') on conflict (target) do nothing returning id"),
            {"t": target, "l": link, "s": source, "r": reason, "p": priority, "st": "approved" if approve else "new", "f": found_in})
        return target, r.scalar() is not None


def push_found() -> int:
    """Найденные в сообщениях ссылки на чаты (локальная join_queue) → очередь на сервере.
    AUTO_JOIN_FOUND=true — сразу одобрены (вступление по очереди, низкий приоритет), иначе ждут решения на сайте."""
    if not enabled():
        return 0
    with session_scope() as db:
        st = db.get(SyncState, FOUND_MARK)
        last = int(st.value) if st and st.value else 0
        rows = list(db.scalars(select(JoinQueue).where(JoinQueue.id > last).order_by(JoinQueue.id)))
    n, sent_to = 0, last
    for r in rows:
        try:
            link = f"https://t.me/{r.target.lstrip('@')}"
            _, new = add(link, priority=3, source="found", reason=r.reason, approve=settings.AUTO_JOIN_FOUND, found_in=r.source_channel_id)
            n += new
        except ValueError:
            pass
        except Exception as e:  # noqa: BLE001 — сервер недоступен: остальные ссылки уйдут в следующий раз
            log.warning("Найденные ссылки не отправлены: %s", e)
            break
        sent_to = r.id
    if sent_to != last:
        with session_scope() as db:
            db.merge(SyncState(key=FOUND_MARK, value=str(sent_to)))
    return n


def publish_login(key: str, qr: str | None, expires=None) -> None:
    """QR для входа (картинка SVG) — на сайт; видит только admin (таблица login_qr). None — вход выполнен, убрать."""
    if not enabled():
        return
    try:
        with _eng().begin() as c:
            c.execute(text(f"insert into {_t('login_qr')} (key, qr, expires_at, updated_at) values (:k, :q, coalesce(:e, now() + interval '30 seconds'), now()) "
                           "on conflict (key) do update set qr = excluded.qr, expires_at = excluded.expires_at, updated_at = now()"),
                      {"k": key, "q": qr, "e": expires})
    except Exception as e:  # noqa: BLE001
        log.warning("QR на сайт не отправлен: %s", e)


def heartbeat(**state) -> None:
    """Сборщик на связи: что делает, когда последний раз был. Сайт показывает это в разделе «Очередь»."""
    from serpin_tg import mirror
    mirror.state("collector", state)
    if not enabled():
        return
    try:
        with _eng().begin() as c:
            c.execute(text(f"insert into {_t('worker_state')} (key, value, updated_at) values ('collector', cast(:v as jsonb), now()) "
                           "on conflict (key) do update set value = excluded.value, updated_at = now()"),
                      {"v": json.dumps({**state, "at": datetime.utcnow().isoformat(timespec="seconds")}, ensure_ascii=False, default=str)})
    except Exception as e:  # noqa: BLE001
        log.warning("Отметка состояния не отправлена: %s", e)


# ── «Отправить на анализ» с сайта (таблица ai_commands, выполняет analyze.py) ──
def take_ai() -> dict | None:
    """Новая команда с сайта. Зависшая (сборщик закрыли посередине) отмечается прерванной: разобранное уже сохранено."""
    if not enabled():
        return None
    try:
        with _eng().begin() as c:
            c.execute(text(f"update {_t('ai_commands')} set status = 'failed', result = 'Прервано: сборщик остановили. Разобранное сохранено, остальное в очереди', "
                           "updated_at = now() where status = 'running' and updated_at < now() - interval '15 minutes'"))
            r = c.execute(text(f"update {_t('ai_commands')} set status = 'running', updated_at = now() where id = "
                               f"(select id from {_t('ai_commands')} where status = 'new' order by id limit 1) returning id, max_messages")).mappings().first()
        return dict(r) if r else None
    except Exception as e:  # noqa: BLE001 — нет связи или таблицы ещё нет (tg.py web-setup)
        log.debug("Команды анализа недоступны: %s", e)
        return None


def update_ai(cid: int, **fields) -> None:
    cols = {k: v for k, v in fields.items() if k in ("status", "total", "done", "result")}
    for attempt in range(3):
        try:
            with _eng().begin() as c:
                c.execute(text(f"update {_t('ai_commands')} set {', '.join(f'{k} = :{k}' for k in cols)}, updated_at = now() where id = :id"), {**cols, "id": cid})
            return
        except Exception as e:  # noqa: BLE001 — ход анализа не должен его обрывать; итог пробуем записать ещё раз
            log.warning("Ход анализа не отправлен: %s", e)
            if cols.get("status") == "running":
                return
            time.sleep(20 * (attempt + 1))


def publish_ai_state() -> None:
    """Готов ли анализ на этом компьютере — сайт показывает рядом с кнопкой."""
    if not enabled():
        return
    from serpin_tg import analyze
    try:
        with _eng().begin() as c:
            c.execute(text(f"insert into {_t('worker_state')} (key, value, updated_at) values ('ai', cast(:v as jsonb), now()) "
                           "on conflict (key) do update set value = excluded.value, updated_at = now()"), {"v": json.dumps(analyze.engine(), ensure_ascii=False)})
    except Exception as e:  # noqa: BLE001
        log.warning("Состояние анализа не отправлено: %s", e)


def queue_rows(limit: int = 50) -> list[dict]:
    with _eng().connect() as c:
        return [dict(r) for r in c.execute(text(
            f"select id, target, status, priority, source, error, title, requested_by, created_at from {_t('chat_queue')} "
            "order by case status when 'approved' then 0 when 'joining' then 1 when 'new' then 2 else 3 end, priority, created_at desc limit :n"),
            {"n": limit}).mappings()]
