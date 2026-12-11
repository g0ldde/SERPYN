"""Локальная копия того, что живёт только на сервере, и резервные копии.

Проекты, правки досье, оценки, проверки реестров, связи графа, уведомления, очередь, журнал пишет сайт — раньше они были
только в Supabase. Теперь сборщик раз в 10 минут копирует их в data/server_copy.db (рядом с локальной базой):
- pull()     — скопировать изменившиеся таблицы; удалённое на сайте не стирается, а помечается (gone_at);
- restore()  — залить копию в новый проект Supabase (tg.py server-restore);
- outbox     — уведомления сначала пишутся сюда, потом уходят на сервер: обрыв связи их не теряет;
- daily()    — раз в день копия обеих баз в data/backup/<дата>/, хранится BACKUP_KEEP последних.

Защита от пустой базы: если DATABASE_URL сменился, копия не обновляется, пока её не восстановят, — иначе пустой новый
проект «удалил» бы всё накопленное. QR входа и команды сборщику не копируются: они временные.
"""
import hashlib
import json
import logging
import shutil
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import JSON, MetaData, Table, func, inspect, null, select, text
from sqlalchemy.engine import make_url

from serpin_tg import control
from serpin_tg.settings import ConfigError, settings

log = logging.getLogger("serpin.mirror")
BACKUP_KEEP = 7
MEDIA_PER_PULL, MEDIA_MAX = 20, 100 * 1024 * 1024
# порядок важен для восстановления: сначала то, на что ссылаются
TABLES = ("projects", "project_links", "dossier_edits", "media", "graph_edges", "registry_checks", "social_sources", "social_posts", "alerts",
          "site_snapshots", "registry_entries", "audit_log", "chat_queue", "chat_settings", "reviews", "wa_chats", "wa_links", "web_access")
APPEND_ONLY = ("audit_log", "site_snapshots")  # только добавляются: берём строки новее последней
NOT_RESTORED = ("web_access",)  # учётные записи привязаны к проекту Supabase: их выдаёт заново tg.py web-user


def folder() -> Path:
    """Папка локальной базы: копии лежат рядом с ней (в тестах — во временной папке)."""
    db = make_url(settings.local_url).database
    return Path(db).parent if db and db != ":memory:" else settings.path("data")


def path() -> Path:
    return folder() / "server_copy.db"


@contextmanager
def _db():
    c = sqlite3.connect(path(), timeout=30)
    try:
        c.execute("pragma journal_mode=wal")
        c.executescript("""
            create table if not exists rows (tbl text, key text, data text not null, seen_at text not null, gone_at text, primary key (tbl, key));
            create table if not exists outbox (key text primary key, data text not null, found_at text not null, sent_at text);
            create table if not exists kv (key text primary key, value text);""")
        with c:
            yield c
    finally:
        c.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get(key: str, default=None):
    with _db() as c:
        r = c.execute("select value from kv where key = ?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def put(key: str, value) -> None:
    with _db() as c:
        c.execute("insert or replace into kv values (?, ?)", (key, json.dumps(value, ensure_ascii=False, default=str)))


def state(who: str, value: dict) -> None:
    """Состояние сборщика для локального сайта. Не мешает сбору, если записать не вышло."""
    try:
        at = datetime.now(timezone.utc)
        put("state:" + who, {"value": {**value, "at": at.replace(tzinfo=None).isoformat(timespec="seconds")}, "at": at.isoformat(timespec="seconds")})
    except Exception as e:  # noqa: BLE001
        log.warning("Состояние сборщика не записано: %s", e)


def rows(tbl: str, gone: bool = False) -> list[dict]:
    with _db() as c:
        return [json.loads(d) for (d,) in c.execute(f"select data from rows where tbl = ?{'' if gone else ' and gone_at is null'}", (tbl,))]


def server_id() -> str:
    u = make_url(settings.server_url)
    # у пулера Supabase адрес общий для всех проектов, проект виден по имени пользователя (postgres.<проект>)
    return hashlib.sha256(f"{u.host}|{u.username}|{u.database}|{settings.server_schema}".encode()).hexdigest()[:16]


# ── Копия серверных таблиц ───────────────────────────────────────────────────
def _hash(conn, tbl: str) -> str | None:
    """Отпечаток таблицы считает сам сервер: не изменилась — не скачиваем."""
    if conn.dialect.name != "postgresql":
        return None
    n, h = conn.execute(text(f"select count(*), md5(coalesce(string_agg(md5(t::text), '' order by md5(t::text)), '')) from {_name(tbl)} t")).one()
    return f"{n}:{h}"


def _name(tbl: str) -> str:
    return control._t(tbl) if settings.server_schema else tbl


def _store(tbl: str, keyed: dict[str, dict], full: bool) -> int:
    now = _now()
    with _db() as c:
        live = {k for (k,) in c.execute("select key from rows where tbl = ? and gone_at is null", (tbl,))}
        c.executemany("insert into rows values (?, ?, ?, ?, null) on conflict (tbl, key) do update set "
                      "data = excluded.data, seen_at = excluded.seen_at, gone_at = null",
                      [(tbl, k, json.dumps(r, ensure_ascii=False, default=str), now) for k, r in keyed.items()])
        gone = live - set(keyed) if full else set()
        if gone and not keyed and len(live) >= 3:
            log.warning("Таблица %s на сервере вдруг пуста — в копии оставлено %s строк", tbl, len(live))
        else:
            c.executemany("update rows set gone_at = ? where tbl = ? and key = ?", [(now, tbl, k) for k in gone])
    return len(keyed)


def pull() -> dict[str, int]:
    """Скопировать изменившееся. Возвращает {таблица: сколько строк взято}."""
    eng, sid, known = control._eng(), server_id(), get("server")
    if known and known != sid:
        raise ConfigError("сервер БД сменился, локальная копия старого сохранена. Перенести её: py -3.11 tg.py server-restore")
    insp = inspect(eng)
    have = set(insp.get_table_names(schema=settings.server_schema))
    out = {}
    for tbl in TABLES:
        if tbl not in have:
            continue
        pk = insp.get_pk_constraint(tbl, schema=settings.server_schema)["constrained_columns"] or ["id"]
        with eng.connect() as conn:
            if tbl in APPEND_ONLY:
                last = get("last:" + tbl, 0)
                got = [dict(r) for r in conn.execute(text(f"select * from {_name(tbl)} where id > :n order by id limit 5000"), {"n": last}).mappings()]
            else:
                h = _hash(conn, tbl)
                if h and h == get("hash:" + tbl):
                    continue
                got = [dict(r) for r in conn.execute(text(f"select * from {_name(tbl)}")).mappings()]
        out[tbl] = _store(tbl, {":".join(str(r[k]) for k in pk): r for r in got}, full=tbl not in APPEND_ONLY)
        if tbl in APPEND_ONLY:
            if got:
                put("last:" + tbl, got[-1]["id"])
        elif h:
            put("hash:" + tbl, h)
    put("server", sid)
    put("pulled_at", _now())
    return out


def _inside(base: Path, rel: str) -> Path | None:
    """Путь приходит с сервера: за пределы папки не выпускаем."""
    p = (base / rel).resolve()
    return p if p.is_relative_to(base.resolve()) and p != base.resolve() else None


def media_file(rel: str) -> Path | None:
    """Локальный файл материала: скачанный сборщиком или скопированный с сайта."""
    for base in (settings.path(settings.MEDIA_DIR), folder() / "media_site"):
        p = _inside(base, rel)
        if p and p.is_file():
            return p
    return None


def pull_media(limit: int = MEDIA_PER_PULL) -> int:
    """Файлы, которые сотрудники загрузили на сайте, — тоже в локальную копию."""
    if not (settings.SUPABASE_URL and settings.SUPABASE_SERVICE_KEY):
        return 0
    from serpin_tg.media import BUCKET
    n = failed = 0
    for r in rows("media"):
        rel = r.get("path") or ""
        dst = _inside(folder() / "media_site", rel) if rel else None
        if dst is None or media_file(rel) or (r.get("size") or 0) > MEDIA_MAX:
            continue
        req = urllib.request.Request(f"{settings.SUPABASE_URL.rstrip('/')}/storage/v1/object/{BUCKET}/{urllib.parse.quote(rel)}",
                                     headers={"apikey": settings.SUPABASE_SERVICE_KEY, "Authorization": f"Bearer {settings.SUPABASE_SERVICE_KEY}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read(MEDIA_MAX + 1)
        except urllib.error.HTTPError as e:
            log.warning("Файл %s не скопирован: хранилище ответило %s", rel, e.code)
            failed += 1
            if failed >= 5:
                break
            continue
        if len(data) > MEDIA_MAX:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(dst)
        n += 1
        if n >= limit:
            break
    return n


def refuted() -> set[int]:
    """Сообщения, по которым последняя оценка сотрудника — «ошибка AI»: в уведомлениях они не учитываются."""
    last: dict[int, dict] = {}
    for r in rows("reviews"):
        if r.get("target_type") == "message" and r.get("aspect") == "ai" and r.get("verdict"):
            k = int(r["target_id"])
            if k not in last or r["id"] > last[k]["id"]:
                last[k] = r
    return {k for k, r in last.items() if r["verdict"] == "refute"}


# ── Уведомления: сначала сюда, потом на сервер ───────────────────────────────
def outbox_add(items: list[dict]) -> None:
    now = _now()
    with _db() as c:
        c.executemany("insert or ignore into outbox values (?, ?, ?, null)",
                      [(a["key"], json.dumps(a, ensure_ascii=False, default=str), now) for a in items])


def outbox_unsent() -> list[dict]:
    with _db() as c:
        return [{**json.loads(d), "found_at": f} for d, f in c.execute("select data, found_at from outbox where sent_at is null order by found_at, key")]


def outbox_sent(keys: list[str]) -> None:
    with _db() as c:
        c.executemany("update outbox set sent_at = ? where key = ?", [(_now(), k) for k in keys])


# ── Восстановление в новый проект ────────────────────────────────────────────
def _value(col, v):
    """Значение из JSON → тип колонки."""
    if isinstance(col.type, JSON):  # None в JSON-колонке — это NULL, а не JSON-значение null
        if isinstance(v, str):  # SQLite отдаёт JSON текстом
            try:
                return json.loads(v)
            except ValueError:
                return v
        return null() if v is None else v
    if v is None or not isinstance(v, str):
        return v
    try:
        t = col.type.python_type
    except NotImplementedError:
        return v
    if t is datetime:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    if t is date:
        return date.fromisoformat(v[:10])
    if t.__name__ == "UUID":
        import uuid
        return uuid.UUID(v)
    return v


def restore(say=print) -> dict:
    """Копия → сервер из DATABASE_URL. Существующие строки не меняются. Всё одной транзакцией: либо целиком, либо никак."""
    eng, sid = control._eng(), server_id()
    if eng.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    pg = eng.dialect.name == "postgresql"
    have = set(inspect(eng).get_table_names(schema=settings.server_schema))
    missing = [t for t in TABLES if rows(t) and t not in have and t not in NOT_RESTORED]
    if missing:
        raise ConfigError(f"На сервере нет таблиц: {', '.join(missing)}. Сначала: tg.py web-setup и whatsapp: wa.py setup")
    out = {}
    with eng.begin() as conn:
        if get("server") != sid and conn.execute(text(f"select count(*) from {_name('projects')}")).scalar():
            raise ConfigError("В новой базе уже есть проекты: номера совпали бы с копией. Восстанавливать нужно в пустую базу")
        for tbl in TABLES:
            data = rows(tbl)
            if tbl in NOT_RESTORED or not data:
                continue
            t = Table(tbl, MetaData(), schema=settings.server_schema, autoload_with=eng)
            before = conn.execute(select(func.count()).select_from(t)).scalar()
            if pg:  # триггеры подменили бы авторов и время и записали бы восстановление в журнал построчно
                conn.execute(text(f"alter table {_name(tbl)} disable trigger user"))
            cols = [c for c in t.columns if any(c.name in r for r in data)]
            for i in range(0, len(data), 200):
                conn.execute(insert(t).values([{c.name: _value(c, r.get(c.name)) for c in cols} for r in data[i:i + 200]]).on_conflict_do_nothing())
            if pg:
                conn.execute(text(f"alter table {_name(tbl)} enable trigger user"))
                if "id" in t.columns:  # следующий номер — после восстановленных
                    conn.execute(text(f"select setval(pg_get_serial_sequence(:t, 'id'), greatest((select max(id) from {_name(tbl)}), 1))"), {"t": _name(tbl)})
            out[tbl] = conn.execute(select(func.count()).select_from(t)).scalar() - before
            if out[tbl] < len(data):
                say(f"  {tbl}: добавлено {out[tbl]} из {len(data)} — остальные уже были на сервере")
    with _db() as c:
        c.execute("delete from kv where key like 'hash:%' or key like 'last:%'")
        c.execute("update outbox set sent_at = null")  # уже восстановленные сервер пропустит по ключу
    put("server", sid)
    from serpin_tg.db import session_scope
    from serpin_tg.models import SyncState
    with session_scope() as db:  # найденные ссылки отправить заново: на новом сервере их может не быть
        db.merge(SyncState(key=control.FOUND_MARK, value="0"))
    if pg:
        out["файлы"] = _restore_files(say)
    return out


def _restore_files(say) -> int:
    from serpin_tg import media
    if not (settings.SUPABASE_URL and settings.SUPABASE_SERVICE_KEY):
        return 0
    n, lost = 0, 0
    for r in rows("media"):
        p = media_file(r.get("path") or "")
        if p is None:
            lost += 1
            continue
        try:
            media._upload(r["path"], p.read_bytes(), r.get("mime") or "application/octet-stream")
            n += 1
        except Exception as e:  # noqa: BLE001
            lost += 1
            log.warning("Файл %s: %s", r["path"], e)
    if lost:
        say(f"  файлов без локальной копии или не загруженных: {lost}")
    return n


def users() -> list[dict]:
    return rows("web_access")


# ── Резервные копии ──────────────────────────────────────────────────────────
def backup(day: str | None = None) -> Path | None:
    """Копия локальной базы и копии сервера в data/backup/<дата>. Уже есть за сегодня — ничего не делает."""
    src = make_url(settings.local_url)
    if not src.drivername.startswith("sqlite"):
        return None
    root = folder() / "backup"
    dst = root / (day or f"{date.today():%Y-%m-%d}")
    if dst.exists():
        return None
    tmp = root / f".{dst.name}.{datetime.now():%H%M%S%f}"
    tmp.mkdir(parents=True)
    try:
        for p in (Path(src.database), path()):
            if not p.is_file():
                continue
            a, b = sqlite3.connect(p, timeout=30), sqlite3.connect(tmp / p.name)
            try:
                a.backup(b)  # цельный снимок, даже если сборщик в это время пишет
                if b.execute("pragma quick_check").fetchone()[0] != "ok":
                    raise RuntimeError(f"копия {p.name} повреждена")
            finally:
                a.close()
                b.close()
        tmp.rename(dst)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        if dst.exists():  # второй сборщик успел раньше
            return None
        raise
    # старше BACKUP_KEEP последних — удалить; трогаем только папки с датой, которые сделали сами
    days = sorted(d for d in root.iterdir() if d.is_dir() and len(d.name) == 10 and d.name[4] == d.name[7] == "-")
    for old in days[:-BACKUP_KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return dst


def tick(out=print) -> None:
    """Раз в 10 минут из обоих сборщиков. Ничего не бросает: сбор важнее копий."""
    try:
        if b := backup():
            out(f"Резервная копия: {b}")
    except Exception as e:  # noqa: BLE001
        log.warning("Резервная копия не сделана: %s", e)
    if not control.enabled():
        return
    try:
        pull()
        pull_media()
    except Exception as e:  # noqa: BLE001
        log.warning("Копия серверных таблиц не обновлена: %s", str(e).splitlines()[0][:200] if str(e) else type(e).__name__)


def status() -> dict:
    at = get("pulled_at")
    old = at and datetime.now(timezone.utc) - datetime.fromisoformat(at) > timedelta(hours=1)
    return {"файл": str(path()), "обновлена": at or "ещё ни разу", "устарела": bool(old or not at),
            "строк": {t: n for t in TABLES if (n := len(rows(t)))}, "уведомлений ждут отправки": len(outbox_unsent())}
