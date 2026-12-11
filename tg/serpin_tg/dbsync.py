"""Синхронизация локальной базы с сервером БД (Supabase PostgreSQL / MySQL / любой SQLAlchemy URL).

- На сервере таблицы живут в отдельной схеме DB_SCHEMA (по умолчанию serpin_tg): чужие таблицы public не трогаются.
- Отправляются только строки, изменённые после прошлой синхронизации (updated_at), вставка-или-обновление по id
  пачками — по одному запросу на 1000 строк, поэтому задержка до сервера почти не влияет на скорость.
- Сбор при этом не зависит от сети: всё сначала пишется локально.
"""
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import event, func, inspect, or_, select, text, update

from serpin_tg import models  # noqa: F401  регистрирует таблицы
from serpin_tg.db import Base, add_missing_columns, engine, make_engine, session_scope
from serpin_tg.models import SyncState
from serpin_tg.settings import ConfigError, safe_url, settings

LAST_PUSH = "last_push"
OVERLAP = 60  # с: повторно берём чуть более старые строки — время изменения ставится раньше, чем запись завершается


def tables():
    return [t for t in Base.metadata.sorted_tables if t.name != "sync_state"]


_engines: dict[tuple, object] = {}
DOWN_PAUSE = 60  # с: после неудачного подключения сервер не трогаем — иначе каждый вызов ждёт по 10–15 с и тормозит сбор
_down_until = 0.0


class ServerDown(ConnectionError):
    """Сервер БД недавно не ответил — ждём DOWN_PAUSE, прежде чем пробовать снова."""


def _mark_down(ctx) -> None:
    """Событие SQLAlchemy handle_error: подключиться не удалось (соединения нет) → пауза. Ошибки самих запросов паузу не включают."""
    global _down_until
    if ctx.connection is None:
        _down_until = time.monotonic() + DOWN_PAUSE


class OneLineOutage(logging.Filter):
    """Сервер недоступен: в окне сборщика одна понятная строка раз в полчаса вместо повторяющихся ошибок подключения."""
    EVERY = 1800

    def __init__(self):
        super().__init__()
        self.last = -self.EVERY

    def filter(self, record: logging.LogRecord) -> bool:
        text_ = record.getMessage()
        if not record.name.startswith("serpin.") or not ("connection failed" in text_ or "сервер БД не отвечал" in text_):
            return True
        if time.monotonic() - self.last < self.EVERY:
            return False
        self.last = time.monotonic()
        record.msg, record.args = "Сервер БД недоступен — работаем локально: собранное сохраняется на компьютере и уйдёт на сервер, когда он ответит.", ()
        return True


def quiet_outage() -> None:
    for h in logging.getLogger().handlers:
        h.addFilter(OneLineOutage())


def server_engine():
    """Одно подключение на процесс: установка TLS-соединения до сервера стоит секунды, пул его переиспользует."""
    if not settings.server_url:
        raise ConfigError("DATABASE_URL в общем .env пуст: впишите строку подключения к серверу БД (postgresql://…)")
    if time.monotonic() < _down_until:
        raise ServerDown(f"сервер БД не отвечал, повтор через {round(_down_until - time.monotonic())} с")
    key = (settings.server_url, settings.server_schema)
    if key not in _engines:
        _engines[key] = make_engine(settings.server_url, settings.server_schema)
        event.listen(_engines[key], "handle_error", _mark_down)
    return _engines[key]


def conflicts(eng, schema: str | None = None) -> list[str]:
    """Таблицы с нашими именами без наших колонок — значит, это чужие таблицы."""
    insp = inspect(eng)
    have = set(insp.get_table_names(schema=schema))
    out = []
    for t in tables():
        if t.name in have:
            cols = {c["name"] for c in insp.get_columns(t.name, schema=schema)}
            core = {c.name for c in t.columns if not c.nullable or c.primary_key}
            if not core <= cols:
                out.append(f"{t.name}: нет колонок {sorted(core - cols)}")
    return out


def counts(eng, schema: str | None = None) -> dict[str, int | None]:
    have = set(inspect(eng).get_table_names(schema=schema))
    with eng.connect() as conn:
        return {t.name: (conn.execute(select(func.count()).select_from(t)).scalar() if t.name in have else None) for t in tables()}


def prepare_server(eng) -> None:
    schema = settings.server_schema
    if schema:
        with eng.begin() as conn:
            conn.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    bad = conflicts(eng, schema)
    if bad:
        raise ConfigError(f"В схеме {schema or 'по умолчанию'} есть чужие таблицы с такими же именами: " + "; ".join(bad))
    add_missing_columns(eng, schema)
    Base.metadata.create_all(eng, tables=tables())
    if eng.dialect.name == "postgresql" and schema:  # новые таблицы сразу закрыты правилами доступа сайта
        from serpin_tg import webaccess
        webaccess.apply(eng)


def check() -> dict:
    eng = server_engine()
    schema = settings.server_schema
    t0 = time.perf_counter()
    with eng.connect() as conn:
        connect_ms = (time.perf_counter() - t0) * 1000
        version = conn.exec_driver_sql("select sqlite_version()" if eng.dialect.name == "sqlite" else "select version()").scalar()
        pings = []
        for _ in range(5):
            t = time.perf_counter()
            conn.execute(text("select 1"))
            pings.append((time.perf_counter() - t) * 1000)
    insp = inspect(eng)
    return {"server": safe_url(settings.server_url), "version": str(version)[:80], "schema": schema, "connect_ms": round(connect_ms),
            "ping_ms": round(sum(pings) / len(pings)), "conflicts": conflicts(eng, schema),
            "our_tables": counts(eng, schema) if schema is None or schema in insp.get_schema_names() else "схема ещё не создана (создастся при db-push)",
            "local": counts(engine)}


def _upsert(conn, table, rows: list[dict]) -> None:
    name = conn.dialect.name
    if name in ("postgresql", "sqlite"):
        if name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        stmt = insert(table).values(rows)
        pk = [c for c in table.primary_key.columns]
        stmt = stmt.on_conflict_do_update(index_elements=pk, set_={c.name: stmt.excluded[c.name] for c in table.columns if not c.primary_key})
    elif name in ("mysql", "mariadb"):
        from sqlalchemy.dialects.mysql import insert
        stmt = insert(table).values(rows)
        stmt = stmt.on_duplicate_key_update({c.name: stmt.inserted[c.name] for c in table.columns if not c.primary_key})
    else:
        raise ConfigError(f"Синхронизация для {name} не поддерживается")
    conn.execute(stmt)


def _get_last() -> datetime | None:
    with session_scope() as db:
        row = db.get(SyncState, LAST_PUSH)
        return datetime.fromisoformat(row.value) if row and row.value else None


def _set_last(at: datetime) -> None:
    with session_scope() as db:
        row = db.get(SyncState, LAST_PUSH) or SyncState(key=LAST_PUSH)
        row.value = at.isoformat()
        db.merge(row)


def _fingerprint() -> str:
    """Отпечаток структуры таблиц + адрес и схема сервера: если не изменился, проверка структуры на сервере не нужна."""
    import hashlib
    spec = "|".join(f"{t.name}:{','.join(c.name for c in t.columns)}" for t in tables())
    return hashlib.sha256(f"{safe_url(settings.server_url)}#{settings.server_schema}#{spec}".encode()).hexdigest()[:16]


def _state(key: str) -> str | None:
    with session_scope() as db:
        row = db.get(SyncState, key)
        return row.value if row else None


def _save_state(key: str, value: str) -> None:
    with session_scope() as db:
        db.merge(SyncState(key=key, value=value))


def _wait_writers() -> None:
    """Дождаться, пока второй сборщик допишет начатое: незавершённая запись не видна отправке, и потом её бы уже не взяли."""
    if engine.dialect.name == "sqlite":
        with engine.connect() as c:
            c.exec_driver_sql("BEGIN IMMEDIATE")
            c.rollback()


def push(full: bool = False, chunk: int = 1000, verify: bool = True) -> dict:
    """Отправляет изменённое с прошлого раза (full — всё). Повторный запуск безопасен: вставка-или-обновление по id.
    verify — сверить число строк локально и на сервере (несколько лишних запросов; автоотправка его не делает)."""
    eng = server_engine()
    _wait_writers()
    started = datetime.utcnow()
    t0 = time.perf_counter()
    fp = _fingerprint()
    if full or _state("server_fp") != fp:  # структура проверяется и создаётся только при первом запуске и после изменений
        prepare_server(eng)
        full = True  # другой сервер или другая структура: отправить всё, а не только изменённое с прошлого раза
    since = None if full else _get_last()
    if since is not None:
        since -= timedelta(seconds=OVERLAP)
    sent = {}
    with engine.connect() as src, eng.begin() as dst:
        for t in tables():
            q = select(t).order_by(*t.primary_key.columns)
            if since is not None:
                q = q.where(or_(t.c.updated_at.is_(None), t.c.updated_at >= since))
            batch, n = [], 0
            for row in src.execute(q).mappings():  # noqa: B007
                batch.append(dict(row))
                if len(batch) >= chunk:
                    _upsert(dst, t, batch)
                    n += len(batch)
                    batch = []
            if batch:
                _upsert(dst, t, batch)
                n += len(batch)
            sent[t.name] = n
    _save_state("server_fp", fp)  # только после удачной отправки: иначе обрыв посередине оставил бы новый сервер неполным
    _set_last(started)
    out = {"server": safe_url(settings.server_url), "schema": settings.server_schema,
           "mode": "всё" if since is None else f"изменённое с {since:%Y-%m-%d %H:%M:%S} UTC",
           "seconds": round(time.perf_counter() - t0, 1), "sent": sent}
    if verify:
        server, local = counts(eng, settings.server_schema), counts(engine)
        out["match"] = {name: f"{local[name]} = {server[name]}" if local[name] == server[name] else f"локально {local[name]}, на сервере {server[name]}"
                        for name in local}
    return out


def stamp_missing() -> None:
    """Строки, созданные до появления updated_at, помечаются текущим временем (иначе они уходили бы при каждой синхронизации)."""
    now = datetime.utcnow()
    with engine.begin() as conn:
        for t in tables():
            conn.execute(update(t).where(t.c.updated_at.is_(None)).values(updated_at=now))


def maybe_push(say=print) -> dict | None:
    """Синхронизация после сбора: ошибка сети не останавливает сбор — данные остаются локально до следующего раза."""
    if not (settings.server_url and settings.SYNC_TO_SERVER):
        return None
    try:
        r = push(verify=False)
        say(f"Сервер: отправлено {sum(r['sent'].values())} строк за {r['seconds']} с")
        return r
    except Exception as e:
        say(f"Сервер недоступен ({type(e).__name__}: {str(e).splitlines()[0][:150]}). Данные сохранены локально, уйдут при следующей синхронизации.")
        return None
