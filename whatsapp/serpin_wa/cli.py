"""Команды сборщика WhatsApp. Запуск: py -3.11 wa.py <команда>  (из папки whatsapp)."""
import argparse
import logging
import sys

from serpin_tg.db import init_db
from serpin_wa.settings import ws


def say(*a) -> None:
    print(*a, flush=True)


def choose(rows: list[dict]) -> list[str]:
    """Выбор групп после входа, если на сайте ещё ничего не выбрано."""
    say("\nГруппы аккаунта:")
    for i, r in enumerate(rows, 1):
        say(f"  {i:>3}. {r['title']}  · участников {r['participants']}{'  · сообщество' if r['kind'] == 'community' else ''}")
    try:
        raw = input(f"\nНомера групп для сбора через пробел (не больше {ws.WA_MAX_CHATS}; Enter — выбрать позже на сайте): ")
    except EOFError:
        return []
    picked = [rows[int(x) - 1]["jid"] for x in raw.replace(",", " ").split() if x.isdigit() and 1 <= int(x) <= len(rows)]
    if len(picked) > ws.WA_MAX_CHATS:
        say(f"Выбрано больше {ws.WA_MAX_CHATS} — беру первые {ws.WA_MAX_CHATS}.")
    return picked[:ws.WA_MAX_CHATS]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    from serpin_tg.dbsync import quiet_outage
    quiet_outage()
    ap = argparse.ArgumentParser(prog="wa.py", description="СЕРПІН: сбор WhatsApp (до 3 групп) → тот же фильтр, AI и риск, что у Telegram")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("login", help="вход по QR, выбор до 3 групп и сбор (дальше — наблюдение)")
    lg.add_argument("--once", action="store_true", help="загрузить историю выбранных групп и выйти")
    sub.add_parser("watch", help="наблюдение за выбранными группами: история, новые сообщения, правки, удаления, участники")
    sub.add_parser("chats", help="группы аккаунта и какие выбраны")
    sl = sub.add_parser("select", help="выбрать группы для сбора: номера из chats (не больше 3); без номеров — снять все")
    sl.add_argument("chats", nargs="*")
    sub.add_parser("logout", help="выйти и удалить сессию этого компьютера")
    sub.add_parser("setup", help="создать на сервере таблицу выбора групп (после tg.py web-setup)")
    args = ap.parse_args()

    init_db()
    from serpin_wa import collector as wa
    if args.cmd == "setup":
        from serpin_wa import server
        server.apply()
        say("Готово: на сервере есть таблицы WhatsApp — выбор групп (не больше 3), вход по QR и команды сборщику с сайта (только admin).")
        return
    if args.cmd == "chats":
        groups, chosen = wa.local_get(wa.GROUPS, []), set(wa.selected())
        if not groups:
            say("Список групп появится после входа: py -3.11 wa.py login")
        for i, g in enumerate(groups, 1):
            say(f"{'✓' if g['jid'] in chosen else ' '} {i:>3}. {g['title']}  · участников {g['participants']}  [{g['jid']}]")
        say(f"\nВыбрано {len(chosen)} из {ws.WA_MAX_CHATS}. Изменить: py -3.11 wa.py select 2 5 7 (номера из списка) или на сайте.")
        return
    if args.cmd == "select":
        groups = wa.local_get(wa.GROUPS, [])
        jids = [groups[int(x) - 1]["jid"] if x.isdigit() and 1 <= int(x) <= len(groups) else x for x in args.chats
                if (x.isdigit() and 1 <= int(x) <= len(groups)) or "@" in x]
        if len(jids) > ws.WA_MAX_CHATS:
            say(f"Можно не больше {ws.WA_MAX_CHATS} групп — беру первые {ws.WA_MAX_CHATS}.")
        chosen = wa.select_chats(jids)
        names = {g["jid"]: g["title"] for g in groups}
        say("Выбраны: " + (", ".join(f"«{names.get(j, j)}»" for j in chosen) or "ничего (сбор WhatsApp на паузе)"))
        say("Сборщик подхватит выбор в течение минуты.")
        return
    try:
        import neonize  # noqa: F401
    except ImportError:
        say("Не установлена библиотека WhatsApp (neonize): py -3.11 -m pip install -r requirements.txt")
        return
    try:
        lock = wa.SingleInstance(ws.path("data/wa.lock")).__enter__()
    except RuntimeError as e:
        say(str(e))
        raise SystemExit(1)
    try:
        col = wa.WaCollector()
        if args.cmd == "logout":
            col.start_client()
            if col.connected.wait(60):
                col.logout()
                say("Выход выполнен: устройство удалено из «Связанных устройств» телефона. Новый вход: py -3.11 wa.py login")
            else:
                say("Не удалось подключиться для выхода. Удалите устройство на телефоне: Связанные устройства → SERPIN → Выйти.")
            col.stop()
            return
        try:
            r = col.run(choose=choose if args.cmd == "login" or not wa.selected() else None, once=args.cmd == "login" and args.once)
            say(f"\nИтого WhatsApp: сохранено {r['saved']} сообщ. (из истории {r['history']}), групп в сборе {r['selected']}")
        except KeyboardInterrupt:
            say("Остановлено. Собранное и сессия сохранены — следующий запуск продолжит без QR.")
        finally:
            col.stop()
    finally:
        lock.__exit__(None, None, None)
