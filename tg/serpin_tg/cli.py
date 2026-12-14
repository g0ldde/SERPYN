"""Команды сборщика. Запуск: py -3.11 tg.py <команда>  (из папки tg или с полным путём к tg.py)."""
import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime

from serpin_tg import ai, report
from serpin_tg.db import init_db, session_scope
from serpin_tg.settings import safe_url, settings


def say(*a) -> None:
    print(*a, flush=True)


def need_keys() -> bool:
    if settings.TG_API_ID and settings.TG_API_HASH:
        return True
    say("В tg/.env не заполнены TG_API_ID и TG_API_HASH (my.telegram.org → API development tools).")
    return False


async def tg_command(args) -> None:
    from serpin_tg.collector import Collector
    from serpin_tg import mapping

    col = Collector()
    try:
        if args.cmd == "login":
            say(await col.login(qr=args.qr))
            return
        if not await col.connect():
            if args.cmd not in ("watch", "collect"):
                say("Вход не выполнен. Сначала: py -3.11 tg.py login (или запустите watch — QR появится и на сайте)")
                return
            say(await col.login_site())
        if args.cmd == "chats":
            items = await col.dialogs(include_private=True)
            for entity, kind in items:
                mark = "× " if kind == "private" and not settings.INCLUDE_PRIVATE else "  "
                uname = getattr(entity, "username", None)
                say(f"{mark}{kind:11s} {entity.id:>14}  {'@' + uname if uname else '':28s} {mapping.entity_title(entity)}")
            say(f"\nВсего {len(items)}. «×» — личные чаты, не собираются (INCLUDE_PRIVATE в .env или --include-private).")
            return
        if args.cmd == "join":
            from serpin_tg import control
            from serpin_tg.detector import load_keywords
            target, new = control.add(args.link, args.priority, "manual", "добавлен из командной строки", True)
            if not new:
                say(f"{target} уже в очереди — вступаю, если он одобрен")
            with session_scope() as db:
                kw = load_keywords(db)
            n = await col.process_joins(kw, 1)
            say("Готово." if n else "Не вступил — статус и причина: py -3.11 tg.py queue")
            from serpin_tg.dbsync import maybe_push
            maybe_push(say)
            return
        if args.cmd == "media":
            n = await col.fetch_media(args.limit)
            say(f"Сохранено фото и видео: {n}")
            from serpin_tg.dbsync import maybe_push
            maybe_push(say)
            return
        total = await col.collect(only=args.only, days=args.days, limit=args.limit, members=False if args.no_members else None,
                                  include_private=True if args.include_private else None)
        a = total.pop("ai")
        say(f"\nИтого: +{total['saved']} сообщ., к AI {total['queued']}, отсеяно {total['skipped']}. AI: {json.dumps(a, ensure_ascii=False)}")
        if a.get("engine") == "manual" and a.get("queued"):
            say("Очередь AI разбирается в Claude Code: /classify-messages (или ai-export / ai-import).")
        if args.cmd == "watch":
            await col.watch()
    finally:
        await col.client.disconnect()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    from serpin_tg.dbsync import quiet_outage
    quiet_outage()
    ap = argparse.ArgumentParser(prog="tg.py", description="СЕРПІН: сбор Telegram → фильтр → AI → отчёт")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("login", help="вход в Telegram (номер и код или --qr)")
    lg.add_argument("--qr", action="store_true")
    sub.add_parser("chats", help="чаты аккаунта")
    for name, text in (("collect", "собрать новое и обработать"), ("watch", "собрать новое и дальше слушать в реальном времени")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--only", nargs="+", help="только эти чаты: @имя, id или точное название")
        p.add_argument("--days", type=int, help=f"глубина первого сбора, дней (по умолчанию {settings.HISTORY_DAYS})")
        p.add_argument("--limit", type=int, help=f"не больше сообщений на чат при первом сборе (по умолчанию {settings.HISTORY_LIMIT})")
        p.add_argument("--no-members", action="store_true", help="не собирать полный список участников (админы — всегда)")
        p.add_argument("--include-private", action="store_true", help="собирать и личные чаты")
    sub.add_parser("status", help="сколько собрано и что в очереди")
    sub.add_parser("process", help="фильтр + AI по необработанному (без Telegram)")
    sub.add_parser("refilter", help="заново прогнать фильтр по отсеянным (после улучшения фильтра)")
    sub.add_parser("retag", help="пересчитать категории и теги проверенных сообщений")
    ex = sub.add_parser("ai-export", help="выгрузить очередь AI для Claude Code")
    ex.add_argument("--limit", type=int, default=100)
    sub.add_parser("ai-login", help="войти в Claude для кнопки «Отправить на анализ» (вход подтверждается в браузере)")
    an = sub.add_parser("analyze", help="разобрать очередь AI сразу (то же, что кнопка «Отправить на анализ» на сайте)")
    an.add_argument("--limit", type=int, default=None, help="не больше стольких сообщений (по умолчанию вся очередь)")
    im = sub.add_parser("ai-import", help="загрузить разметку из Claude Code")
    im.add_argument("path")
    rp = sub.add_parser("report", help="отчёт в data/results/")
    rp.add_argument("--top", type=int, default=15)
    sub.add_parser("db-check", help="проверить сервер БД (DATABASE_URL из общего .env)")
    pp = sub.add_parser("db-push", help="отправить на сервер изменённое с прошлого раза")
    pp.add_argument("--full", action="store_true", help="отправить всё заново")
    jn = sub.add_parser("join", help="вступить в чат по ссылке и сразу собрать (через очередь на сервере)")
    jn.add_argument("link", help="https://t.me/имя, @имя или https://t.me/+приглашение")
    jn.add_argument("--priority", type=int, choices=[1, 2, 3], default=1)
    sub.add_parser("queue", help="очередь чатов на вступление (с сайта и найденные)")
    sub.add_parser("alerts", help="правила раннего предупреждения: создать новые уведомления (на сервере)")
    nt = sub.add_parser("notify", help="отправить новые уведомления в Telegram-чат (бот); --test — пробное сообщение")
    nt.add_argument("--test", action="store_true")
    md = sub.add_parser("media", help="скачать фото и видео сообщений с признаками")
    md.add_argument("--limit", type=int, default=None)
    st = sub.add_parser("sites", help="снимки сайтов проектов: текст, изменения, возраст домена")
    st.add_argument("--force", action="store_true", help="снять все сразу, не дожидаясь SITES_EVERY_HOURS")
    st.add_argument("--limit", type=int, default=None)
    sub.add_parser("web-setup", help="правила доступа сайта к данным в Supabase (только чтение, только допущенным)")
    wu = sub.add_parser("web-user", help="выдать доступ к сайту: создать учётную запись по e-mail; --remove — забрать; без e-mail — список")
    wu.add_argument("email", nargs="?")
    wu.add_argument("--remove", action="store_true")
    wu.add_argument("--role", choices=["admin", "analyst"], default="analyst", help="admin — очередь чатов и приоритеты; analyst — просмотр и оценки")
    sub.add_parser("server-copy", help="обновить локальную копию серверных таблиц (проекты, досье, оценки, уведомления, журнал)")
    sr = sub.add_parser("server-restore", help="залить локальную копию в новый проект Supabase (адрес — в общем .env)")
    sr.add_argument("--yes", action="store_true", help="подтвердить запись на сервер")
    sub.add_parser("backup", help="резервная копия баз в data/backup (сборщик делает её сам раз в день)")
    si = sub.add_parser("site", help="локальный сайт на базе этого компьютера, без Supabase: http://127.0.0.1:5180")
    si.add_argument("--port", type=int, default=5180)
    si.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    init_db()
    if args.cmd in ("db-check", "db-push"):
        from serpin_tg import dbsync
        try:
            res = dbsync.check() if args.cmd == "db-check" else dbsync.push(full=args.full)
        except Exception as e:
            where = safe_url(settings.server_url) if settings.server_url else "сервер не задан"
            say(f"Ошибка БД ({where}): {type(e).__name__}: {str(e).splitlines()[0][:300]}")
            raise SystemExit(1)
        say(json.dumps(res, ensure_ascii=False, indent=1))
        return
    if args.cmd == "ai-login":
        from serpin_tg import analyze
        try:
            say("Готово: можно нажимать «Отправить на анализ» на сайте." if analyze.login() else "Вход не выполнен. Запустите ещё раз и подтвердите вход в браузере.")
        except analyze.NotReady as e:
            say(str(e))
        return
    if args.cmd == "analyze":
        from serpin_tg import analyze
        try:
            say(analyze.summary(analyze.run(args.limit, lambda done, total: say(f"разобрано {done} из {total}"))))
        except analyze.NotReady as e:
            say(str(e))
        return
    if args.cmd == "site":
        from serpin_tg import localsite
        localsite.serve(args.port, not args.no_browser, say)
        return
    if args.cmd in ("server-copy", "server-restore", "backup"):
        from serpin_tg import mirror
        if args.cmd == "backup":
            b = mirror.backup()
            say(f"Резервная копия: {b}" if b else "Копия за сегодня уже есть: " + str(mirror.folder() / "backup"))
            return
        try:
            if args.cmd == "server-copy":
                mirror.pull()
                mirror.pull_media()
            elif not args.yes:
                say(f"Будет записано на сервер {safe_url(settings.server_url) if settings.server_url else '(не задан)'}:")
                say(json.dumps(mirror.status(), ensure_ascii=False, indent=1))
                say("Перед этим на новом проекте: py -3.11 tg.py db-push, web-setup и в папке whatsapp: py -3.11 wa.py setup. Сборщики остановите.")
                say("Подтвердить: py -3.11 tg.py server-restore --yes")
                return
            else:
                say(json.dumps(mirror.restore(say), ensure_ascii=False, indent=1))
                if mirror.users():
                    say("Доступы выдайте заново (пароли новые):")
                for u in mirror.users():
                    say(f"  py -3.11 tg.py web-user {u['email']} --role {u['role']}")
        except Exception as e:
            say(f"Не получилось: {type(e).__name__}: {str(e).splitlines()[0][:300]}")
            say("Локальная копия не изменилась.")
            raise SystemExit(1)
        say(json.dumps(mirror.status(), ensure_ascii=False, indent=1))
        return
    if args.cmd in ("web-setup", "web-user"):
        from serpin_tg import webaccess
        if args.cmd == "web-setup":
            names = webaccess.apply()
            say(f"Готово: схема {settings.server_schema} закрыта для анонимных запросов, чтение — только допущенным ({len(names)} таблиц).")
        elif not args.email:
            for email, role, at in webaccess.list_users():
                say(f"{email}  {role}  (с {at:%Y-%m-%d})")
        elif args.remove:
            say(f"Доступ забран: {webaccess.remove_user(args.email)}")
        else:
            uid, pw = webaccess.add_user(args.email, args.role)
            say(f"Доступ к сайту открыт: {args.email} (роль {args.role})")
            if pw:
                say(f"Создана учётная запись. Временный пароль (показывается один раз): {pw}")
            else:
                say("Учётная запись уже была — пароль прежний.")
        return
    if args.cmd == "notify":
        from serpin_tg import notify
        say(notify.test() if args.test else f"Отправлено уведомлений: {notify.run(100)}" if notify.configured()
            else "Бот не настроен: впишите NOTIFY_BOT_TOKEN и NOTIFY_CHAT_ID в tg/.env")
        return
    if args.cmd == "queue":
        from serpin_tg import control
        status = {"new": "ждёт решения", "approved": "одобрен", "joining": "вступаю", "joined": "вступил", "requested": "заявка отправлена",
                  "failed": "ошибка", "rejected": "отклонён"}
        for r in control.queue_rows(100):
            say(f"{status.get(r['status'], r['status']):18s} п{r['priority']}  {r['target']:32s} {r['title'] or ''}  {r['error'] or ''}  "
                f"[{r['source']}, {r['requested_by'] or ''}]")
        return
    if args.cmd in ("login", "chats", "collect", "watch", "join", "media"):
        if need_keys():
            from serpin_tg.launcher import LOCKS, Lock
            lock = Lock(LOCKS["telegram"], "Сборщик Telegram") if args.cmd in ("collect", "watch") else None
            try:
                lock and lock.__enter__()  # два сборщика на одной сессии отключают друг друга
            except RuntimeError as e:
                say(str(e))
                raise SystemExit(1)
            try:
                asyncio.run(tg_command(args))
            except KeyboardInterrupt:
                say("Остановлено. Собранное сохранено.")
            finally:
                lock and lock.__exit__(None, None, None)
        return
    from sqlalchemy import func, select
    from serpin_tg.models import Channel, Message

    with session_scope() as db:
        if args.cmd == "status":
            by = dict(db.execute(select(Message.filter_status, func.count()).group_by(Message.filter_status)).all())
            say(json.dumps({"chats": db.scalar(select(func.count()).select_from(Channel)), "messages": sum(by.values()), "by_status": by,
                            "ai_provider": ai.provider(), "local_db": safe_url(settings.local_url),
                            "server": f"{safe_url(settings.server_url)} · схема {settings.server_schema}" if settings.server_url else "не задан"},
                           ensure_ascii=False))
        elif args.cmd == "process":
            f = ai.run_filter(db)
            say(json.dumps({"filter": f, "ai": ai.process(db)}, ensure_ascii=False))
        elif args.cmd == "refilter":
            n = 0
            for x in db.scalars(select(Message).where(Message.filter_status == "skipped", Message.service_action.is_(None), Message.text != "")):
                x.filter_status, x.msg_class = "pending", None
                n += 1
            db.flush()
            say(f"Повторно проверено {n}: {json.dumps(ai.run_filter(db), ensure_ascii=False)}")
        elif args.cmd == "retag":
            say(json.dumps(ai.retag(db), ensure_ascii=False, indent=1))
        elif args.cmd == "ai-export":
            folder = settings.path(settings.BATCH_DIR)
            folder.mkdir(parents=True, exist_ok=True)
            ai.run_filter(db)
            path = folder / f"batch_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
            n = ai.export_batch(db, path, args.limit)
            if n:
                say(f"Выгружено: {n}\nПакет: {path}\nПрофили чатов: {path.with_suffix('.chats.json')}\nРезультат: {path.with_suffix('.result.jsonl')}")
            else:
                path.unlink(missing_ok=True)
                path.with_suffix(".chats.json").unlink(missing_ok=True)
                say("Очередь AI пуста")
        elif args.cmd == "ai-import":
            from pathlib import Path
            res = ai.import_batch(db, Path(args.path))
            say(json.dumps({k: v for k, v in res.items() if k != "errors"}, ensure_ascii=False))
            for e in res["errors"][:20]:
                say("  ошибка:", e)
        elif args.cmd == "alerts":
            from serpin_tg import alerts
            say(f"Новых уведомлений: {alerts.run(db)} (сайт: раздел «Уведомления»)")
        elif args.cmd == "sites":
            from serpin_tg import sites
            say(json.dumps(sites.run(db, args.limit, args.force), ensure_ascii=False))
        elif args.cmd == "report":
            out, text = report.build(db, args.top)
            say(text + f"\n\nФайлы: {out}")
