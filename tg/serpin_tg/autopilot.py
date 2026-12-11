"""То, что СЕРПІН делает сам, без кнопок (работает, пока открыт локальный сайт):

  1. проекты — чаты, связанные общими кошельками, телефонами, сайтами, приглашениями, администраторами или одинаковыми текстами,
     объединяются в досье, если в них набралось ≥3 признаков пирамиды, из них ≥1 ключевой;
  2. списки — раз в сутки обновляются реестры АФМ и МФЦА (registries.py);
  3. сверка — каждое досье и каждый чат с признаками проверяется по загруженным спискам, результат пишется в досье.

Всё помечено как автоматическое. Решение сотрудника сильнее: удалённый проект не создаётся снова, убранный чат не возвращается,
отклонённое совпадение не появляется повторно, досье «не пирамида» и «архив» не пополняются.
"""
import logging
import re
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from itertools import combinations

from sqlalchemy import func, select

from serpin_tg import analyze, localsite, mirror, osint, registries, sites
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, Identifier, IdentifierOccurrence, Membership, Message, Person
from serpin_tg.settings import PROJECT, settings

log = logging.getLogger("serpin.autopilot")
WHO = "автоматически"
KEY_SIGNS = {"S1", "S3", "S4"}
STRONG = {"wallet": "кошелёк", "phone": "телефон", "card": "карта", "referral_link": "реферальная ссылка", "referral_code": "реферальный код", "email": "почта", "bin": "БИН", "bot": "бот"}
VIDEO = re.compile(r"(^|\.)(youtube\.com|youtu\.be|instagram\.com|tiktok\.com)$", re.I)
LINK_MIN = 3  # одна общая ссылка (2 балла) — ещё не одна схема: нужно второе подтверждение
SEEN = "auto_project_seen"  # чаты, которые программа уже распределяла: второй раз не трогает
SOURCES = "registry_sources"
FOLDER = PROJECT / "reestry"  # сюда сотрудник кладёт файлы, которые программам скачивать нельзя
wake = threading.Event()
_force = threading.Event()


# ── Проекты ──────────────────────────────────────────────────────────────────
def evidence(kind: str, value: str) -> tuple[str, str, int] | None:
    """(ключ, подпись, баллы) — чем общий реквизит связывает два чата. Общие сервисы (Zoom, YouTube) сами по себе — ничем."""
    if kind in STRONG:
        return f"{kind}:{value}", f"{STRONG[kind]} {value}", 2
    if kind == "tg_username":
        return f"tg:{value.lower()}", f"упоминается {value}", 1
    if kind in ("domain", "url"):
        own = sites.host_of(value)
        if own:
            return f"site:{own}", f"сайт {own}", 2
        rest = re.sub(r"^\w+://", "", value)
        host, _, path = rest.partition("/")
        if kind == "url" and len(path) >= 3 and not VIDEO.search(host):  # приглашение в чат, конкретная встреча
            return f"url:{value}", f"ссылка {value[:80]}", 2
    return None


def pairs(db) -> dict[tuple[int, int], dict[str, tuple[str, int]]]:
    """Связи чатов: (a, b) → {ключ: (подпись, баллы)}."""
    where, label = defaultdict(set), {}
    q = select(Identifier.kind, Identifier.value_normalized, func.coalesce(IdentifierOccurrence.channel_id, Message.channel_id)) \
        .join(IdentifierOccurrence, IdentifierOccurrence.identifier_id == Identifier.id).outerjoin(Message, Message.id == IdentifierOccurrence.message_id)
    for kind, value, cid in db.execute(q):
        e = evidence(kind, value)
        if e and cid:
            where[e[0]].add(cid)
            label[e[0]] = e[1:]
    names = {}
    for pid, cid, u, f, l in db.execute(select(Membership.person_id, Membership.channel_id, Person.username, Person.first_name, Person.last_name).join(Person, Person.id == Membership.person_id)
                                        .where(Membership.role != "member", Person.is_bot.is_not(True))):
        where[f"admin:{pid}"].add(cid)
        names[pid] = " ".join(x for x in (f, l) if x) or (f"@{u}" if u else f"№ {pid}")
        label[f"admin:{pid}"] = (f"общий администратор {names[pid]}", 2)
    texts = defaultdict(set)
    for m in db.scalars(select(Message).where(func.length(Message.text) >= analyze.SAME_TEXT_MIN)):
        k = analyze.same_key(m)
        if k:
            texts[k].add(m.channel_id)
    out: dict = defaultdict(dict)
    for k, cs in where.items():
        for a, b in combinations(sorted(cs), 2):
            out[a, b][k] = label[k]
    same = Counter(p for cs in texts.values() for p in combinations(sorted(cs), 2))
    for p, n in same.items():
        out[p]["texts"] = (f"одинаковые тексты: {n}", 2 if n >= 3 else 1)
    return out


def weight(ev: dict) -> int:
    return sum(w for _, w in ev.values())


def why(ev: dict, limit: int = 4) -> str:
    top = sorted(ev.values(), key=lambda x: -x[1])
    return "; ".join(t for t, _ in top[:limit]) + (f"; ещё совпадений: {len(top) - limit}" if len(top) > limit else "")


def groups(links: dict, free: set[int]) -> list[list[int]]:
    parent = {c: c for c in free}

    def find(x):
        while parent[x] != x:
            x = parent[x]
        return x
    for (a, b), ev in links.items():
        if a in free and b in free and weight(ev) >= LINK_MIN:
            parent[find(a)] = find(b)
    out = defaultdict(list)
    for c in sorted(free):
        out[find(c)].append(c)
    return list(out.values())


def root_domain(host: str) -> str:
    p = host.split(".")
    return ".".join(p[-3:] if len(p) > 2 and p[-2] in ("com", "org", "net", "co", "edu") else p[-2:])


def describe(db, ids: list[int], links: dict) -> tuple[str, str | None]:
    """Название и сайт проекта: самый крупный чат группы; сайт — тот, что встречается хотя бы в двух её чатах."""
    ch = {c.id: c for c in db.scalars(select(Channel).where(Channel.id.in_(ids)))}
    n = Counter()
    for (a, b), ev in links.items():
        if a in ch and b in ch:
            n.update(root_domain(k[5:]) for k in ev if k.startswith("site:"))
    domain = n.most_common(1)[0][0] if n else None
    big = max(ch.values(), key=lambda c: (c.participants_count or 0, -c.id))
    name = re.sub(r"[^\w\s«»\"'&+.,:|()/-]", "", big.title or "").strip() or f"Чат {big.id}"
    if domain and osint.norm(domain.split(".")[0]) not in osint.norm(name).replace(" ", ""):
        name += f" ({domain})"
    return name, domain


def projects_tick() -> list[str]:
    """Новые проекты и новые чаты в существующих. Возвращает, что сделано."""
    done = []
    with session_scope() as db:
        all_ids = set(db.scalars(select(Channel.id)))
        links = pairs(db)
        signs, posts, cats = defaultdict(Counter), Counter(), defaultdict(Counter)
        for cid, s, cat in db.execute(select(Message.channel_id, Message.ai_signs, Message.category).where(Message.ai_signs.is_not(None))):
            if s:
                signs[cid].update(s.keys())
                posts[cid] += 1
                if cat:
                    cats[cid][cat] += 1
        with localsite._db() as c:
            projects = {p["id"]: p for p in localsite._all(c, "projects")}
            own = [x for x in localsite._all(c, "project_links") if x["target_type"] == "channel"]
            taken = {int(x["target_id"]) for x in own}
            seen = set(mirror.get(SEEN, []))
            free = all_ids - taken - seen

            def add(pid: int, cid: int, note: str) -> None:
                r = {"id": localsite._next(c, "project_links"), "project_id": pid, "target_type": "channel", "target_id": cid, "note": note, "created_by": WHO, "created_at": localsite.now(),
                     "updated_by": WHO, "updated_at": localsite.now()}
                localsite._put(c, "project_links", r)
                localsite._audit(c, "insert", "project_links", r["id"], after=r, who=WHO)
                seen.add(cid)

            # 1. новый чат той же схемы — в существующее досье
            for cid in sorted(free):
                best = max(((weight(ev), int(x["project_id"]), ev) for x in own if (ev := links.get(tuple(sorted((cid, int(x["target_id"]))))))), key=lambda t: t[:2], default=None)
                p = projects.get(best[1]) if best else None
                if p and p.get("status") == "active" and best[0] >= LINK_MIN:
                    add(p["id"], cid, "Добавлен автоматически: " + why(best[2]))
                    done.append(f"«{p['name']}»: добавлен чат № {cid}")
            # 2. новые досье
            for g in groups(links, free - seen):
                codes = Counter()
                for cid in g:
                    codes.update(signs[cid])
                if len(codes) < 3 or not KEY_SIGNS & set(codes) or sum(posts[x] for x in g) < 3:
                    continue
                name, domain = describe(db, g, links)
                cat = sum((cats[x] for x in g), Counter()).most_common(1)
                at = localsite.now()
                r = {**localsite.DEFAULTS["projects"], "id": localsite._next(c, "projects"), "name": name, "domain": domain, "category": cat[0][0] if cat else None,
                     "description": f"Создано автоматически: чатов — {len(g)}, признаки {', '.join(sorted(codes, key=lambda s: int(s[1:])))} в {sum(posts[x] for x in g)} сообщениях. Состав и название проверьте и при необходимости исправьте.",
                     "created_by": WHO, "created_at": at, "updated_by": WHO, "updated_at": at}
                localsite._put(c, "projects", r)
                localsite._audit(c, "insert", "projects", r["id"], after=r, who=WHO)
                for cid in g:
                    ev = max((e for k, e in links.items() if cid in k and (k[0] in g and k[1] in g)), key=weight, default=None)
                    add(r["id"], cid, "Связь с другими чатами: " + why(ev) if ev else "Признаки в сообщениях чата")
                done.append(f"создано досье «{name}»: чатов {len(g)}")
    if done:
        mirror.put(SEEN, sorted(seen))
    return done


# ── Списки ───────────────────────────────────────────────────────────────────
def sources() -> list[dict]:
    """Состояние списков для страницы «Реестры»."""
    st = mirror.get(SOURCES, {})
    out = [{"key": k, "title": t, "page": u, "auto": True, **st.get(k, {})} for k, t, u, _ in registries.AUTO]
    return out + [{"key": k, "title": t, "page": u, "auto": False, **st.get(k, {})} for k, t, u in registries.ARRFR_FILES]


def _due(s: dict) -> bool:
    if not s.get("tried_at") or _force.is_set():
        return True
    return datetime.now(timezone.utc) - datetime.fromisoformat(s["tried_at"]) > (timedelta(hours=1) if s.get("error") else timedelta(hours=settings.REGISTRY_EVERY_HOURS))


def _replace(reg: str, kind: str, rows: list[dict], title: str, log_it: bool) -> str:
    """Заменить автоматически загруженный список целиком; загруженное сотрудником через сайт не трогаем."""
    at = localsite.now()
    with localsite._db() as c:
        for r in localsite._all(c, "registry_entries"):
            if r["registry"] == reg and r["list_kind"] == kind and r.get("created_by") == WHO:
                c.execute("delete from rows where tbl = 'registry_entries' and key = ?", (str(r["id"]),))
        for r in rows:
            localsite._put(c, "registry_entries", {"id": localsite._next(c, "registry_entries"), **r, "created_by": WHO, "created_at": at})
        if log_it:
            localsite._audit(c, "import_registry", "registry_entries", None, note=f"{title}: строк {len(rows)}", who=WHO)
    return at


def files_tick() -> list[str]:
    """Файлы из папки reestry: новый или заменённый загружается сам; раз в день перечитывается — сроки приостановки лицензий проходят."""
    done = []
    for (key, title, url), masks, parse in zip(registries.ARRFR_FILES, (("*.pdf", "*.csv"), ("*.xlsx",)), (registries.parse_warning, registries.parse_arrfr)):
        files = [f for m in masks for f in FOLDER.glob(m) if not f.name.startswith("~$")] if FOLDER.is_dir() else []
        files = sorted((f for f in files if f.suffix != ".csv" or not f.with_suffix(".pdf").is_file()), key=lambda f: f.stat().st_mtime, reverse=True)
        s = mirror.get(SOURCES, {}).get(key, {})
        mark = [date.today().isoformat(), *(f"{f.name}:{f.stat().st_mtime_ns}" for f in files)]
        if not files or s.get("mark") == mark:
            continue
        bad, kind = [], key.split(":")[1]
        for f in files:
            try:
                rows = parse(f)
            except Exception as e:  # noqa: BLE001 — не тот файл, открыт в Excel, повреждён
                bad.append(f"{f.name}: {e if isinstance(e, ValueError) else 'не удалось прочитать'}"[:300])
                continue
            fresh = s.get("file") != f.name or s.get("rows") != len(rows)
            at = _replace("ARRFR", kind, [{**r, "registry": "ARRFR", "list_kind": kind, "url": url, "source_file": "АРРФР: " + title.split(" (")[0]} for r in rows], "АРРФР: " + title, fresh)
            s = {**s, "rows": len(rows), "ok_at": at, "file": f.name, "loaded_version": s.get("site_updated") if fresh else s.get("loaded_version")}
            if fresh:
                done.append(f"АРРФР, {title}: {len(rows)}")
            break
        mirror.put(SOURCES, {**mirror.get(SOURCES, {}), key: {**s, "mark": mark, "file_error": "; ".join(bad) or None}})
    return done


def lists_tick(site=None) -> list[str]:
    """Обновить списки, которым пора. Сайт не ответил или отдал подозрительно мало — остаётся прежний список."""
    st, done = mirror.get(SOURCES, {}), []
    due = [k for k in [*(a[0] for a in registries.AUTO), *(f[0] for f in registries.ARRFR_FILES)] if _due(st.get(k, {}))]
    _force.clear()
    if not due:
        return done
    site = site or registries.Site()
    for key, title, _, load in registries.AUTO:
        if key not in due:
            continue
        reg, kind = key.split(":")
        s = {**st.get(key, {}), "tried_at": localsite.now(), "error": None}
        try:
            rows = load(site)
            if len(rows) < (s.get("rows") or 0) / 2:
                raise osint.CantRead(f"на сайте только {len(rows)} строк вместо {s['rows']}")
            s.update(rows=len(rows), ok_at=_replace(reg, kind, rows, title, s.get("rows") != len(rows)))
            done.append(f"{title}: {len(rows)}")
        except Exception as e:  # noqa: BLE001 — один сайт не мешает другому
            s["error"] = str(e)[:200]
            log.warning("%s: %s", title, e)
        st[key] = s
        mirror.put(SOURCES, st)
    for key, _, url in registries.ARRFR_FILES:
        if key in due:
            s = {**st.get(key, {}), "tried_at": localsite.now(), "error": None}
            try:
                s["site_updated"] = registries.updated(site.page(url)) or s.get("site_updated")
            except Exception as e:  # noqa: BLE001
                s["error"] = str(e)[:200]
            st[key] = s
            mirror.put(SOURCES, st)
    return done


# ── Сверка ───────────────────────────────────────────────────────────────────
def subjects(db, c) -> dict[tuple[str, int], dict]:
    """Что сверять: досье под наблюдением и чаты с признаками → названия, БИН, сайты."""
    ch = {x.id: x.title for x in db.scalars(select(Channel))}
    flagged = {cid for cid, s in db.execute(select(Message.channel_id, Message.ai_signs).where(Message.ai_signs.is_not(None))) if s}
    found = defaultdict(lambda: {"names": [], "bins": [], "domains": []})
    q = select(func.coalesce(IdentifierOccurrence.channel_id, Message.channel_id), Identifier.kind, Identifier.value_normalized) \
        .join(Identifier, Identifier.id == IdentifierOccurrence.identifier_id).outerjoin(Message, Message.id == IdentifierOccurrence.message_id).where(Identifier.kind.in_(("bin", "company_name", "domain", "url"))).distinct()
    for cid, kind, v in db.execute(q):
        if kind == "company_name":
            found[cid]["names"].append(v)
        elif kind == "bin":
            found[cid]["bins"] += [b for b in registries.bins(v) if b]
        elif h := sites.host_of(v):
            found[cid]["domains"].append(h)
    uniq = lambda xs: list(dict.fromkeys(x for x in xs if x))  # noqa: E731
    out = {("channel", i): {"names": uniq([ch[i], *found[i]["names"]]), "bins": uniq(found[i]["bins"]), "domains": uniq(found[i]["domains"])} for i in flagged if i in ch}
    plinks = localsite._all(c, "project_links")
    for p in localsite._all(c, "projects"):
        if p.get("status") != "active":
            continue
        ids = [int(x["target_id"]) for x in plinks if x["project_id"] == p["id"] and x["target_type"] == "channel"]
        co = osint.company(p)
        out["project", p["id"]] = {"names": uniq([re.sub(r"\s*\([\w.-]+\.\w+\)$", "", p["name"]), p.get("legal_name"), *(ch.get(i) for i in ids), *(n for i in ids for n in found[i]["names"])]),
                                   "bins": uniq([co["bin"], *(b for i in ids for b in found[i]["bins"])]), "domains": uniq([co["domain"], *(d for i in ids for d in found[i]["domains"])])}
    return out


def checks_tick() -> list[str]:
    """Сверить всё с загруженными списками. Запись меняется, только когда изменился результат; решения сотрудников не трогаются."""
    done, t = [], datetime.now(timezone.utc)
    with session_scope() as db, localsite._db() as c:
        entries = localsite._all(c, "registry_entries")
        if not entries:
            return done
        ix, have = registries.index(entries), defaultdict(list)
        for r in localsite._all(c, "registry_checks"):
            have[r["target_type"], int(r["target_id"])].append(r)
        for (tt, tid), sub in subjects(db, c).items():
            old, want = have[tt, tid], registries.compare(sub, ix)
            keys = {w["key"] for w in want}
            for r in old:
                if r.get("checked_by") == WHO and r.get("key") not in keys:  # название исправили или список обновился — вывод устарел
                    c.execute("delete from rows where tbl = 'registry_checks' and key = ?", (str(r["id"]),))
                    localsite._audit(c, "delete", "registry_checks", r["id"], before=r, note="совпадение больше не подтверждается списком", who=WHO)
            for w in want:
                sure = w.pop("sure")
                mine = next((r for r in old if r.get("key") == w["key"]), None)
                if mine:
                    if mine.get("checked_by") == WHO and t - datetime.fromisoformat(mine["checked_at"]) > timedelta(hours=settings.REGISTRY_EVERY_HOURS):
                        localsite._put(c, "registry_checks", {**mine, **w, "checked_at": localsite.now()})
                    continue
                if w["status"] != "warning" and any(r["registry"] == w["registry"] and r["status"] != "warning" and r.get("checked_by") != WHO for r in old):
                    continue  # лицензию уже проверил человек
                r = {"id": localsite._next(c, "registry_checks"), "target_type": tt, "target_id": tid, **w, "checked_by": WHO, "checked_at": localsite.now()}
                localsite._put(c, "registry_checks", r)
                localsite._audit(c, "insert", "registry_checks", r["id"], after=r, who=WHO)
                done.append(f"{tt} {tid}: {w['registry']} {w['status']}")
                if w["status"] == "warning" and tt == "project":
                    at = localsite.now()
                    localsite._put(c, "alerts", {**localsite.DEFAULTS["alerts"], "id": localsite._next(c, "alerts"), "key": f"registry:{tt}:{tid}:{w['key']}", "type": "registry_warning",
                                                 "severity": "critical" if sure else "high", "title": f"Совпадение с реестром: {w['subject']}", "body": w["details"], "target_type": tt, "target_id": tid,
                                                 "evidence": [{"registry_check_id": r["id"]}], "created_by": WHO, "created_at": at, "updated_at": at, "comment": None})
    return done


# ── Цикл ─────────────────────────────────────────────────────────────────────
def refresh() -> None:
    """Кнопка «Обновить списки»."""
    _force.set()
    wake.set()


def tick() -> list[str]:
    done = []
    for on, step in ((settings.AUTO_PROJECTS, projects_tick), (settings.AUTO_REGISTRIES, files_tick), (settings.AUTO_REGISTRIES, checks_tick), (settings.AUTO_REGISTRIES, lists_tick), (settings.AUTO_REGISTRIES, checks_tick)):
        if on:
            try:
                done += step()
            except Exception as e:  # noqa: BLE001 — сбой одного шага не останавливает остальные
                log.exception("%s", step.__name__)
                print(f"Автоматика, {step.__name__}: {type(e).__name__}: {e}", flush=True)
    return done


def loop() -> None:
    while True:
        for x in tick():
            print(f"{datetime.now():%H:%M:%S} {x}", flush=True)
        localsite._osint_wake.set()  # новое досье — сразу и сбор из интернета
        wake.wait(120)
        wake.clear()
