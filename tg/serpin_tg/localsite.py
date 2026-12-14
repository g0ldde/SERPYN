"""Локальный сайт без Supabase: py -3.11 tg.py site → http://127.0.0.1:5180

Та же папка web/, но вместо Supabase отвечает этот процесс: собранное — прямо из локальной базы (tg.db),
то, что вносят на сайте, — в data/local_site.db. Открыт только этому компьютеру, вход не нужен (роль admin).

Действует на сборщики сразу: приоритет и пауза чатов, выбор групп WhatsApp (пока сервер недоступен).
Не работает локально: вступление в чаты из очереди, команды и QR WhatsApp с сайта, снимки сайтов.
Внесённое здесь на сервер само не уходит — это рабочая площадка на время, пока базы нет.
"""
import json
import mimetypes
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sqlalchemy import select

from serpin_tg import analyze, mirror, osint
from serpin_tg.db import Base, engine, session_scope
from serpin_tg.models import Channel, Message
from serpin_tg.settings import PROJECT, settings

WEB = PROJECT / "web"
EMAIL = "local@serpin"


def _token() -> str:
    """Ключ вкладки хранится между запусками: после перезапуска сайта открытая страница работает дальше, а не просит войти."""
    t = mirror.get("local_site_token", None)
    if not t:
        t = secrets.token_urlsafe(18)
        mirror.put("local_site_token", t)
    return t


TOKEN = _token()
COLLECTED = ("channels", "persons", "memberships", "messages", "identifiers", "identifier_occurrences", "join_queue", "channel_snapshots")
WRITABLE = ("projects", "project_links", "dossier_edits", "media", "graph_edges", "registry_checks", "social_sources", "social_posts", "alerts",
            "reviews", "chat_queue", "chat_settings", "registry_entries")
KEYS = {"chat_settings": ("channel_id",), "dossier_edits": ("target_type", "target_id")}
UNIQUE = {"chat_queue": ("target",), "project_links": ("project_id", "target_type", "target_id")}
DEFAULTS = {"alerts": {"status": "new", "read_by": [], "evidence": []}, "projects": {"status": "active", "fields": {}}, "chat_queue": {"status": "new", "source": "manual", "attempts": 0}}
CHILDREN = {"projects": ("project_links", "osint_findings", "osint_runs"), "social_sources": ("social_posts",)}
PARENT = {"projects": "project_id", "social_sources": "source_id"}
_lock = threading.RLock()


class Refused(Exception):
    def __init__(self, message: str, status: int = 400, code: str = ""):
        super().__init__(message)
        self.status, self.code = status, code


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _db():
    with _lock:
        c = sqlite3.connect(mirror.folder() / "local_site.db", timeout=30)
        try:
            c.execute("create table if not exists rows (tbl text, key text, data text not null, primary key (tbl, key))")
            c.execute("create table if not exists seq (tbl text primary key, n integer not null)")
            with c:
                yield c
        finally:
            c.close()


def _key(tbl: str, r: dict) -> str:
    return ":".join(str(r[k]) for k in KEYS.get(tbl, ("id",)))


def _put(c, tbl: str, r: dict) -> None:
    c.execute("insert or replace into rows values (?, ?, ?)", (tbl, _key(tbl, r), json.dumps(r, ensure_ascii=False, default=str)))


def _next(c, tbl: str) -> int:
    c.execute("insert into seq values (?, 1) on conflict (tbl) do update set n = n + 1", (tbl,))
    return c.execute("select n from seq where tbl = ?", (tbl,)).fetchone()[0]


def _all(c, tbl: str) -> list[dict]:
    return [json.loads(d) for (d,) in c.execute("select data from rows where tbl = ?", (tbl,))]


def seed() -> None:
    """Первый запуск: то, что успели скопировать с сервера."""
    with _db() as c:
        if c.execute("select 1 from seq where tbl = '_seeded'").fetchone():
            return
        for tbl in WRITABLE + ("audit_log", "site_snapshots"):
            top = 0
            for r in mirror.rows(tbl):
                _put(c, tbl, r)
                top = max(top, int(r.get("id") or 0))
            c.execute("insert or replace into seq values (?, ?)", (tbl, top))
        for cid, (prio, on) in mirror.get("chat_settings", {}).items():
            _put(c, "chat_settings", {"channel_id": int(cid), "priority": prio, "enabled": bool(on)})
        c.execute("insert into seq values ('_seeded', 1)")


def _audit(c, action: str, tbl: str | None, row_id, before=None, after=None, note=None, who: str = EMAIL) -> None:
    n = _next(c, "audit_log")
    _put(c, "audit_log", {"id": n, "at": now(), "actor": who, "action": action, "table_name": tbl, "row_id": None if row_id is None else str(row_id),
                          "before": before, "after": after, "note": note})


# ── Чтение ───────────────────────────────────────────────────────────────────
def _alerts(c) -> None:
    """Уведомления, найденные сборщиками: они ждут сервера в ящике mirror.outbox."""
    have = {r.get("key") for r in _all(c, "alerts")}
    with mirror._db() as m:
        found = [(k, json.loads(d), at) for k, d, at in m.execute("select key, data, found_at from outbox order by found_at, key")]
    for k, a, at in found:
        if k not in have:
            _put(c, "alerts", {**DEFAULTS["alerts"], **a, "id": _next(c, "alerts"), "created_by": "сборщик", "created_at": at, "updated_at": at, "comment": None})


def _collected_media() -> list[dict]:
    out = []
    with session_scope() as db:
        for mid, ex in db.execute(select(Message.id, Message.extra).where(Message.extra.is_not(None))):
            s = (ex or {}).get("media_saved") or {}
            if s.get("local"):
                rel = s["local"].replace("\\", "/").split("/media/", 1)[-1]
                mime = s.get("mime") or ""
                out.append({"id": -mid, "target_type": "message", "target_id": mid, "path": rel, "name": rel.rsplit("/", 1)[-1], "mime": mime, "size": s.get("size"),
                            "kind": "image" if mime.startswith("image/") else "video" if mime.startswith("video/") else "file", "created_by": "сборщик"})
    return out


def _wa():
    """Модуль сборщика WhatsApp: у него свой формат выбора групп в локальной базе."""
    p = str(PROJECT / "whatsapp")
    if p not in sys.path:
        sys.path.insert(0, p)
    from serpin_wa import collector
    return collector


def _wa_chats() -> list[dict]:
    wa = _wa()
    chosen = wa.cap(wa.local_get(wa.SELECTED, []))
    groups = wa.local_get(wa.GROUPS, [])
    with session_scope() as db:
        ids = {(c.extra or {}).get("jid"): c.id for c in db.scalars(select(Channel).where(Channel.platform == "whatsapp"))}
    groups += [{"jid": j, "title": j} for j in chosen if j not in {g["jid"] for g in groups}]
    return [{**g, "kind": "group", "selected": g["jid"] in chosen, "selected_at": None, "channel_id": ids.get(g["jid"]), "left_at": None,
             "status": "наблюдение" if g["jid"] in chosen else None} for g in groups]


def table(tbl: str) -> list[dict]:
    if tbl in COLLECTED:
        with engine.connect() as c:
            return [{k: v.isoformat() if isinstance(v, datetime) else v for k, v in r.items()} for r in c.execute(select(Base.metadata.tables[tbl])).mappings()]
    if tbl == "web_access":
        return [{"user_id": "local", "email": EMAIL, "role": "admin"}]
    if tbl == "worker_state":
        return [{"key": k, "value": v["value"], "updated_at": v["at"]} for k in ("collector", "whatsapp") if (v := mirror.get("state:" + k))] \
            + [{"key": "ai", "value": analyze.engine(), "updated_at": now()}]
    if tbl == "wa_chats":
        return _wa_chats()
    if tbl in ("wa_login", "login_qr", "wa_commands", "wa_links"):
        return []
    if tbl == "registry_sources":
        from serpin_tg import autopilot
        return autopilot.sources()
    if tbl == "collectors":
        from serpin_tg import launcher
        return launcher.status()
    if tbl not in WRITABLE + ("audit_log", "site_snapshots", "ai_commands", "osint_runs", "osint_findings"):
        raise Refused(f"нет таблицы {tbl}", 404, "PGRST205")
    with _db() as c:
        if tbl == "alerts":
            _alerts(c)
        out = _all(c, tbl)
    return out + _collected_media() if tbl == "media" else out


def _comparable(v):
    if isinstance(v, (int, float)):
        return (0, float(v))
    s = str(v)
    if re.match(r"^\d{4}-\d\d-\d\d[T ]", s):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return (1, (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())
        except ValueError:
            pass
    return (2, s)


def match(params: list[tuple[str, str]]):
    """Условия PostgREST, которыми пользуется сайт: eq и gte."""
    conds = []
    for k, v in params:
        if k in ("select", "order", "limit", "on_conflict", "offset"):
            continue
        op, _, x = v.partition(".")
        if op not in ("eq", "gte"):
            raise Refused(f"условие {op} локальный сайт не поддерживает")
        conds.append((k, op, x))

    def ok(r: dict) -> bool:
        for k, op, x in conds:
            v = r.get(k)
            if v is None or (op == "eq" and str(v) != x) or (op == "gte" and _comparable(v) < _comparable(x)):
                return False
        return True
    return ok, bool(conds)


def read(tbl: str, params: list[tuple[str, str]], start: int, end: int) -> list[dict]:
    ok, _ = match(params)
    q = dict(params)
    out = [r for r in table(tbl) if ok(r)]
    if q.get("order"):
        col, _, way = q["order"].split(",")[0].partition(".")
        out.sort(key=lambda r: (r.get(col) is not None, _comparable(r.get(col)) if r.get(col) is not None else (0, 0.0),
                                r["id"] if isinstance(r.get("id"), int) else 0), reverse=way.startswith("desc"))  # в одно мгновение — по номеру
    if q.get("limit"):
        out = out[:int(q["limit"])]
    return out[start:end + 1]


# ── Запись ───────────────────────────────────────────────────────────────────
def _apply_settings(c) -> None:
    """Приоритет и пауза — сборщикам: без связи с сервером они берут их отсюда."""
    mirror.put("chat_settings", {str(r["channel_id"]): [r.get("priority", 2), bool(r.get("enabled", True))] for r in _all(c, "chat_settings")})


def _ai_command(body: dict) -> list[dict]:
    """«Отправить на анализ»: разбор идёт в отдельном потоке этого же процесса, ход — в строке команды."""
    limit = body.get("max_messages")
    if limit is not None and not 1 <= int(limit) <= 5000:
        raise Refused("число сообщений — от 1 до 5000")
    with _db() as c:
        if any(r["status"] in ("new", "running") for r in _all(c, "ai_commands")):
            raise Refused("Анализ уже идёт — дождитесь его окончания", 409)
        at = now()
        row = {"id": _next(c, "ai_commands"), "max_messages": limit, "status": "new", "total": None, "done": None, "result": None,
               "created_by": EMAIL, "created_at": at, "updated_at": at}
        _put(c, "ai_commands", row)
        _audit(c, "insert", "ai_commands", row["id"], after=row)

    def update(**fields) -> None:
        with _db() as c:
            r = next(r for r in _all(c, "ai_commands") if r["id"] == row["id"])
            _put(c, "ai_commands", {**r, **fields, "updated_at": now()})
    threading.Thread(target=analyze.job, args=(limit, update), name="analyze", daemon=True).start()
    return [row]


def _interrupted() -> None:
    """Сайт закрыли посередине анализа: команда не должна вечно висеть «выполняется»."""
    with _db() as c:
        for r in _all(c, "ai_commands"):
            if r["status"] in ("new", "running"):
                _put(c, "ai_commands", {**r, "status": "failed", "updated_at": now(),
                                        "result": "Прервано: сайт остановили. Разобранное сохранено, остальное в очереди"})
        for r in _all(c, "osint_runs"):
            if r["status"] == "running":  # «new» остаётся в очереди и выполнится
                _put(c, "osint_runs", {**r, "status": "failed", "step": None, "updated_at": now(), "result": "Прервано: сайт остановили. Запустите сбор ещё раз"})


# ── Сведения из интернета (osint.py): команды с сайта и автоматический сбор ──
_osint_wake = threading.Event()


def osint_start(pid, who: str) -> list[dict]:
    """Поставить сбор в очередь; выполняет его один поток — компании проверяются по одной."""
    with _db() as c:
        p = next((r for r in _all(c, "projects") if str(r["id"]) == str(pid)), None)
        if not p:
            raise Refused("досье не найдено", 404)
        if any(r["status"] in ("new", "running") for r in _all(c, "osint_runs") if r["project_id"] == p["id"]):
            raise Refused("Сбор по этой компании уже идёт", 409)
        co = osint.company(p)
        if not co["names"] and not co["domain"]:
            raise Refused("Укажите в досье название или сайт компании")
        at = now()
        row = {"id": _next(c, "osint_runs"), "project_id": p["id"], "status": "new", "step": None, "result": None, "search": None, "created_by": who, "created_at": at, "updated_at": at}
        _put(c, "osint_runs", row)
        _audit(c, "insert", "osint_runs", row["id"], after=row)
    _osint_wake.set()
    return [row]


def _osint_save(c, pid: int, found: list[dict], who: str) -> list[dict]:
    """Новые находки; уже известные обновляются, решение сотрудника не сбрасывается."""
    have = {r["key"]: r for r in _all(c, "osint_findings") if r["project_id"] == pid}
    new, at = [], now()
    for f in found:
        old = have.get(f["key"])
        if old and old["via"] in ("page", "staff") and f["via"] == "search":  # сегодня страница не открылась — прочитанное раньше полнее
            f = {}
        r = {**(old or {"id": _next(c, "osint_findings"), "project_id": pid, "verdict": None, "created_by": who, "created_at": at}), **f, "updated_at": at}
        _put(c, "osint_findings", r)
        have[r["key"]] = r
        if not old:
            new.append(r)
    return new


def osint_paste(body: dict) -> list[dict]:
    """Отзывы, которые сотрудник скопировал из своего браузера."""
    url = str(body.get("url") or "").strip()
    if url and not re.match(r"https?://", url):
        raise Refused("ссылка должна начинаться с https://")
    source = osint.kind_of(url, "", {"domain": None})[1] if url else "вставлено сотрудником"
    found = osint.review_findings(str(body.get("text") or "")[:300_000], url, source or "вставлено сотрудником")
    if not found:
        raise Refused("В тексте не нашлось отзывов: скопируйте страницу с отзывами целиком")
    with _db() as c:
        p = next((r for r in _all(c, "projects") if str(r["id"]) == str(body.get("project_id"))), None)
        if not p:
            raise Refused("досье не найдено", 404)
        new = _osint_save(c, p["id"], found, EMAIL)
        _audit(c, "insert", "osint_findings", p["id"], note=f"отзывы вставлены: {len(found)}, новых {len(new)} · {url or 'без ссылки'}")
    return new


def osint_verdict(params: list, body: dict) -> list[dict]:
    if body.get("verdict") not in (None, "confirm", "reject") or set(body) != {"verdict"}:
        raise Refused("можно изменить только решение: подтвердить или «не относится»")
    ok, narrowed = match(params)
    if not narrowed:
        raise Refused("изменение без условия запрещено")
    out = []
    with _db() as c:
        for r in [r for r in _all(c, "osint_findings") if ok(r)]:
            n = {**r, "verdict": body["verdict"], "verdict_by": EMAIL, "verdict_at": now()}
            _put(c, "osint_findings", n)
            _audit(c, "update", "osint_findings", r["id"], r, n)
            out.append(n)
    return out


def _osint_run(run: dict) -> None:
    def update(**f) -> None:
        with _db() as c:
            r = next((r for r in _all(c, "osint_runs") if r["id"] == run["id"]), None)
            if r:  # досье могли удалить, пока шёл сбор
                _put(c, "osint_runs", {**r, **f, "updated_at": now()})
    try:
        with _db() as c:
            p = next((r for r in _all(c, "projects") if r["id"] == run["project_id"]), None)
        if not p:
            return
        update(status="running", step="Готовлю запросы")
        res = osint.collect(p, lambda step: update(step=step))
        with _db() as c:
            if not any(r["id"] == p["id"] for r in _all(c, "projects")):
                return
            new = _osint_save(c, p["id"], res["findings"], "сборщик")
            bad = [f for f in new if f["worries"] and f["match"] != "name"]
            if bad:
                at = now()
                _put(c, "alerts", {**DEFAULTS["alerts"], "id": _next(c, "alerts"), "key": f"osint:{p['id']}:{run['id']}", "type": "osint", "severity": "info",
                                   "title": f"В интернете найдены жалобы: {p['name']}", "body": "\n".join(f"{f['source']}: упоминается «{', '.join(f['worries'])}»" for f in bad[:5]),
                                   "target_type": "project", "target_id": p["id"], "evidence": [{"url": f["url"]} for f in bad[:10]],
                                   "created_by": "сборщик", "created_at": at, "updated_at": at, "comment": None})
        tail = [f"прочитано страниц {res['pages']}", f"отрывков из поиска {res['snippets']}"] if res["search"] != "no_key" else []
        notes = [x for x in (res["search_note"], res["site_note"] and "Сайт компании: " + res["site_note"]) if x]
        update(status="done", step=None, search=res["search"], result=" · ".join([f"Найдено {len(res['findings'])}, новых {len(new)}", *tail, *notes]))
    except Exception as e:  # noqa: BLE001 — одна неудача не останавливает остальные
        update(status="failed", step=None, result=f"Не удалось: {e}"[:300])


def suspicious(p: dict, links: list[dict]) -> bool:
    """Досье, по которому сбор запускается сам: риск задан вручную (средний или высокий) или в его чатах ≥3 признаков, из них ≥1 ключевой."""
    if p.get("status") != "active" or p.get("risk_level") == "LOW":
        return False
    if p.get("risk_level"):
        return True
    ids = [int(x["target_id"]) for x in links if x["project_id"] == p["id"] and x["target_type"] == "channel"]
    if not ids:
        return False
    with session_scope() as db:
        signs = {s for (a,) in db.execute(select(Message.ai_signs).where(Message.channel_id.in_(ids), Message.ai_signs.is_not(None))) for s in (a or {})}
    return len(signs) >= 3 and bool(signs & {"S1", "S3", "S4"})


def osint_due() -> list[int]:
    if not settings.OSINT_AUTO:
        return []
    with _db() as c:
        projects, links, runs = _all(c, "projects"), _all(c, "project_links"), _all(c, "osint_runs")
    out, t = [], datetime.now(timezone.utc)
    for p in projects:
        co = osint.company(p)
        if not (co["domain"] or (co["names"] and osint.search_ready())) or not suspicious(p, links):
            continue
        last = max((r for r in runs if r["project_id"] == p["id"]), key=lambda r: r["id"], default=None)
        if last:
            if last["status"] in ("new", "running"):
                continue
            age = t - datetime.fromisoformat(last["updated_at"])
            fresh = timedelta(days=settings.OSINT_EVERY_DAYS) if last["status"] == "done" and last["search"] == "ok" else timedelta(days=1)
            if age < fresh and not (last["search"] == "no_key" and osint.search_ready()):  # ключ появился — собираем сразу
                continue
        out.append(p["id"])
    return out


def osint_tick() -> int:
    """Один проход: сначала команды с сайта, затем досье, которым пора. Возвращает, сколько собрано."""
    for pid in osint_due():
        try:
            osint_start(pid, "сборщик")
        except Refused:
            pass
    with _db() as c:
        todo = sorted((r for r in _all(c, "osint_runs") if r["status"] == "new"), key=lambda r: (r["created_by"] != EMAIL, r["id"]))
    for r in todo:
        _osint_run(r)
    return len(todo)


def _osint_loop() -> None:
    while True:
        _osint_wake.wait(60)
        _osint_wake.clear()
        try:
            osint_tick()
        except Exception as e:  # noqa: BLE001
            print(f"Сбор из интернета: {type(e).__name__}: {e}", flush=True)


def write(method: str, tbl: str, params: list[tuple[str, str]], body) -> list[dict]:
    if tbl == "wa_chats" and method == "PATCH":
        wa, jid = _wa(), dict(params).get("jid", "")[3:]
        chosen = [j for j in wa.cap(wa.local_get(wa.SELECTED, [])) if j != jid]
        if body.get("selected"):
            if len(chosen) >= 3:
                raise Refused("Можно выбрать не больше 3 чатов WhatsApp: сначала снимите выбор с другого")
            chosen.append(jid)
        wa._local_set(wa.SELECTED, chosen)
        with _db() as c:
            _audit(c, "update", tbl, jid, after={"selected": bool(body.get("selected"))})
        return [r for r in _wa_chats() if r["jid"] == jid]
    if tbl == "ai_commands" and method == "POST":
        return _ai_command(body)
    if tbl == "osint_runs" and method == "POST":
        return osint_start(body.get("project_id"), EMAIL)
    if tbl == "osint_findings" and method in ("POST", "PATCH"):
        return osint_paste(body) if method == "POST" else osint_verdict(params, body)
    if tbl == "registry_sources" and method == "POST":
        from serpin_tg import autopilot
        autopilot.refresh()
        return []
    if tbl == "collectors" and method == "POST":
        from serpin_tg import launcher
        names = list(launcher.NAMES) if body.get("target") == "all" else [str(body.get("target"))]
        try:
            out = launcher.start(names)
        except (RuntimeError, ValueError) as e:
            raise Refused(str(e)) from None
        with _db() as c:
            _audit(c, "start", "collectors", ",".join(names))
        return out
    if tbl == "wa_commands":
        raise Refused("В локальном режиме команды WhatsApp с сайта не работают: перезапустите whatsapp\\run.bat")
    if tbl == "chat_queue" and method == "POST":
        raise Refused("Без сервера очередь вступлений не работает. Вступите в чат в приложении Telegram с рабочего аккаунта — сборщик подхватит его с первым новым сообщением")
    if tbl not in WRITABLE:
        raise Refused("Локальный сайт эту таблицу не меняет", 403)
    at, out = now(), []
    with _db() as c:
        if method == "POST":
            have = _all(c, tbl) if tbl in KEYS or tbl in UNIQUE else []
            for b in body if isinstance(body, list) else [body]:
                stamp = {"updated_at": at, "updated_by": EMAIL}
                old = next((r for r in have if _key(tbl, r) == _key(tbl, b)), None) if tbl in KEYS else None
                if old:
                    r = {**old, **b, **stamp}
                else:
                    u = UNIQUE.get(tbl)
                    if u and any(all(str(x.get(k)) == str(b.get(k)) for k in u) for x in have):
                        raise Refused("такая запись уже есть", 409, "23505")
                    r = {**DEFAULTS.get(tbl, {}), **b, **stamp, "created_at": at, "created_by": EMAIL}
                    if tbl not in KEYS:
                        r["id"] = _next(c, tbl)
                    r.update({"reviews": {"reviewer": EMAIL}, "registry_checks": {"checked_at": at, "checked_by": EMAIL}, "chat_queue": {"requested_by": EMAIL}}.get(tbl, {}))
                _put(c, tbl, r)
                have.append(r)
                out.append(r)
                if tbl != "registry_entries":  # массовая загрузка — одной записью через log_action
                    _audit(c, "update" if old else "insert", tbl, _key(tbl, r), old, r)
        else:
            ok, narrowed = match(params)
            if not narrowed:
                raise Refused("изменение без условия запрещено")
            for r in [r for r in _all(c, tbl) if ok(r)]:
                if method == "PATCH":
                    n = {**r, **body, "updated_at": at, "updated_by": EMAIL, **({"checked_by": EMAIL, "checked_at": at} if tbl == "registry_checks" else {})}
                    _put(c, tbl, n)
                    out.append(n)
                else:
                    c.execute("delete from rows where tbl = ? and key = ?", (tbl, _key(tbl, r)))
                    out.append(r)
                    for child in CHILDREN.get(tbl, ()):
                        for x in _all(c, child):
                            if str(x.get(PARENT[tbl])) == str(r["id"]):
                                c.execute("delete from rows where tbl = ? and key = ?", (child, _key(child, x)))
                if tbl != "registry_entries":
                    _audit(c, "update" if method == "PATCH" else "delete", tbl, _key(tbl, r), r, out[-1] if method == "PATCH" else None)
        if tbl == "chat_settings":
            _apply_settings(c)
    return out


# ── HTTP ─────────────────────────────────────────────────────────────────────
def config_js(origin: str) -> str:
    session = {"access_token": TOKEN, "refresh_token": TOKEN, "expires_at": int(time.time() * 1000) + 365 * 864 * 10 ** 5, "email": EMAIL}
    return (f"window.SERPIN_CONFIG = {json.dumps({'supabaseUrl': origin, 'anonKey': 'local', 'schema': 'serpin_tg', 'refreshSeconds': 15, 'local': True})};\n"
            f"try {{ sessionStorage.setItem('serpin.session', {json.dumps(json.dumps(session))}); }} catch (e) {{ /* приватный режим */ }}\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "serpin-local"

    def log_message(self, *a):
        pass

    def send(self, status: int, data: bytes, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")  # другой сайт не подключит config.js и картинки отсюда
        self.end_headers()
        self.wfile.write(data)

    def json(self, obj, status: int = 200) -> None:
        self.send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

    def handle_any(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):  # чужой домен, направленный на 127.0.0.1
            return self.json({"message": "только с этого компьютера"}, 403)
        u = urllib.parse.urlsplit(self.path)
        path, params = urllib.parse.unquote(u.path), urllib.parse.parse_qsl(u.query, keep_blank_values=True)
        try:
            if path.startswith(("/rest/", "/auth/", "/storage/")):
                return self.api(path, params, raw)
            if self.command != "GET":
                raise Refused("нет такого адреса", 405)
            if path == "/config.js":
                return self.send(200, config_js(f"http://{self.headers['Host']}").encode(), "text/javascript; charset=utf-8")
            f = mirror._inside(WEB, path.lstrip("/") or "index.html")
            if not f or not f.is_file():
                raise Refused("нет такого файла", 404)
            mime = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".woff2": "font/woff2"}.get(f.suffix) or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            self.send(200, f.read_bytes(), mime + ("; charset=utf-8" if mime.startswith("text/") else ""))
        except Refused as e:
            self.json({"message": str(e), "code": e.code}, e.status)
        except (ConnectionError, BrokenPipeError):
            pass
        except Exception as e:  # noqa: BLE001
            self.json({"message": f"{type(e).__name__}: {e}"}, 400)

    def api(self, path: str, params: list, raw: bytes) -> None:
        signed = path.startswith("/storage/v1/object/local/")
        allowed = dict(params).get("token") == TOKEN if signed else self.headers.get("Authorization") == f"Bearer {TOKEN}"
        if path == "/auth/v1/token":
            if self.headers.get("apikey") != "local":
                raise Refused("нет доступа", 403)
            return self.json({"access_token": TOKEN, "refresh_token": TOKEN, "expires_in": 365 * 86400, "user": {"id": "local", "email": EMAIL}})
        if not allowed:
            raise Refused("сайт перезапускали — обновите страницу", 401)
        if path.startswith("/auth/"):
            return self.json({})
        if path.startswith("/storage/"):
            return self.storage(path.removeprefix("/storage/v1/object/"), raw)
        tbl = path.removeprefix("/rest/v1/")
        body = json.loads(raw) if raw else None
        if tbl == "rpc/log_action":
            with _db() as c:
                _audit(c, str(body.get("action"))[:40], body.get("table_name"), body.get("row_id"), note=str(body.get("note") or "")[:1000])
            return self.json({})
        if self.command == "GET":
            a, _, b = (self.headers.get("Range") or "0-999").partition("-")
            return self.json(read(tbl, params, int(a), int(b or 999)))
        self.json(write(self.command, tbl, params, body), 201 if self.command == "POST" else 200)

    def storage(self, rest: str, raw: bytes) -> None:
        kind, _, rel = rest.partition("/")
        if kind == "sign":
            rel = rel.partition("/")[2]
            if not mirror.media_file(rel):
                raise Refused("файла нет на этом компьютере", 404)
            return self.json({"signedURL": f"/object/local/{urllib.parse.quote(rel)}?token={TOKEN}"})
        if kind == "local":
            f = mirror.media_file(rel)
            if not f:
                raise Refused("файла нет на этом компьютере", 404)
            mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            return self.send(200, f.read_bytes(), mime if mime.split("/")[0] in ("image", "video") and "svg" not in mime or mime == "application/pdf" else "application/octet-stream")
        base = mirror.folder() / "media_site"
        if self.command == "DELETE":
            for p in json.loads(raw)["prefixes"]:
                f = mirror._inside(base, p)
                if f and f.is_file():
                    f.unlink()
            return self.json([])
        f = mirror._inside(base, rel)
        if self.command != "POST" or not f:
            raise Refused("нет такого адреса", 404)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(raw)
        self.json({"Key": rel})

    do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = handle_any


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # второй запуск на том же порту должен сказать об этом, а не молча делить порт


def make(port: int) -> Server:
    seed()
    srv = Server(("127.0.0.1", port), Handler)  # порт занят — исключение: работающий сайт не трогаем
    _interrupted()
    return srv


def serve(port: int = 5180, browser: bool = True, say=print) -> None:
    url = f"http://127.0.0.1:{port}"
    try:
        srv = make(port)
    except OSError:
        say(f"Порт {port} занят — похоже, локальный сайт уже запущен: {url}")
        srv = None
    if browser:
        import webbrowser
        webbrowser.open(url)
    if srv is None:
        return
    say(f"Локальный сайт: {url}  (база: {settings.local_url})\nОстановка: Ctrl+C или закрыть окно")
    threading.Thread(target=_osint_loop, name="osint", daemon=True).start()
    from serpin_tg import autopilot  # проекты, официальные списки и сверка — сами
    threading.Thread(target=autopilot.loop, name="autopilot", daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        say("Сайт остановлен.")
    finally:
        srv.server_close()
