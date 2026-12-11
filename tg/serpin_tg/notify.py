"""Уведомления в Telegram-чат через бота: новые записи serpin_tg.alerts → сообщение «Срочно / Важно / К сведению».

Работает в обоих сборщиках (Telegram watch и WhatsApp watch) раз в SYNC_EVERY — пока хоть один запущен, уведомления уходят.
Дубли исключены: запись помечается sent_to_bot = true в той же транзакции, в которой выбирается
(select … for update skip locked), — два сборщика не отправят одно и то же. Не отправилось (нет сети) — пометка снимается.

Настройки (tg/.env): NOTIFY_BOT_TOKEN — токен бота (@BotFather), NOTIFY_CHAT_ID — id чата или канала (через запятую — несколько),
NOTIFY_MIN_SEVERITY — с какой важности отправлять (critical | high | info), NOTIFY_MAX_AGE_HOURS — старые не досылать, SITE_URL — ссылка на сайт.
Бот должен быть добавлен в чат (в канал — администратором).
"""
import html
import json
import logging
import urllib.error
import urllib.request
from datetime import timezone, timedelta

from sqlalchemy import text

from serpin_tg import control
from serpin_tg.settings import settings

log = logging.getLogger("serpin.notify")
SEVERITY = ("critical", "high", "info")
HEAD = {"critical": "🔴 <b>СРОЧНО</b> — обратите внимание", "high": "🟠 <b>ВАЖНО</b>", "info": "🔵 К сведению"}
TARGET = {"channel": "Чат", "person": "Участник", "project": "Проект", "identifier": "Реквизит", "social": "Страница"}
KZ = timezone(timedelta(hours=5))


def configured() -> bool:
    return bool(control.enabled() and settings.NOTIFY_BOT_TOKEN and chats())


def chats() -> list[str]:
    """id чатов. У групп и каналов id отрицательный (-100…); если минус потерялся при копировании — добавляем."""
    out = []
    for x in (settings.NOTIFY_CHAT_ID or "").split(","):
        x = x.strip()
        if x.isdigit() and x.startswith("100") and len(x) >= 13:
            x = "-" + x
        if x:
            out.append(x)
    return out


def _send(chat: str, text_: str) -> None:
    req = urllib.request.Request(f"https://api.telegram.org/bot{settings.NOTIFY_BOT_TOKEN}/sendMessage", method="POST",
                                 data=json.dumps({"chat_id": chat, "text": text_, "parse_mode": "HTML",
                                                  "disable_web_page_preview": True}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:  # 400/403: неверный chat_id, бот не добавлен в чат — текст ошибки от Telegram
        body = json.loads(e.read() or b"{}")
    if not body.get("ok"):
        raise RuntimeError(body.get("description") or "Telegram не принял сообщение")


def site_link(alert_id) -> str:
    """Ссылка на уведомление. Адрес часто копируют вместе с разделом (…app/#aiqueue) — всё после # отбрасываем."""
    return f"{settings.SITE_URL.split('#')[0].rstrip('/')}/#alerts/{alert_id}"


def message(r: dict, target_title: str | None = None) -> str:
    e = html.escape
    at = r["created_at"].astimezone(KZ).strftime("%d.%m.%Y %H:%M") if r.get("created_at") else ""
    lines = [HEAD.get(r["severity"], HEAD["info"]), "", f"<b>{e(r['title'] or '')}</b>"]
    if r.get("body"):
        lines.append(e(r["body"][:1500]))
    if r.get("target_type"):
        lines.append(f"\n{TARGET.get(r['target_type'], r['target_type'])}: {e(target_title or '#' + str(r.get('target_id') or ''))}")
    if at:
        lines.append(f"🕒 {at} (Астана)")
    if settings.SITE_URL:
        lines.append(f'<a href="{e(site_link(r["id"]))}">Открыть на сайте СЕРПІН</a>')
    lines.append("<i>Автоматический вывод — требует проверки сотрудником.</i>")
    return "\n".join(lines)


def _title(conn, target_type: str | None, target_id) -> str | None:
    table = {"channel": ("channels", "title"), "project": ("projects", "name")}.get(target_type or "")
    if not table or target_id is None:
        return None
    try:
        return conn.execute(text(f"select {table[1]} from {control._t(table[0])} where id = :id"), {"id": target_id}).scalar()
    except Exception:  # noqa: BLE001
        return None


def run(limit: int = 20) -> int:
    """Отправить новые уведомления. Возвращает, сколько отправлено."""
    if not configured():
        return 0
    allowed = list(SEVERITY[:SEVERITY.index(settings.NOTIFY_MIN_SEVERITY) + 1]) if settings.NOTIFY_MIN_SEVERITY in SEVERITY else ["critical", "high"]
    try:
        with control._eng().begin() as c:
            rows = [dict(r) for r in c.execute(text(
                f"update {control._t('alerts')} set sent_to_bot = true where id in ("
                f"  select id from {control._t('alerts')} where not sent_to_bot and status <> 'closed' and severity = any(:sev)"
                f"  and created_at >= now() - make_interval(hours => :h) order by created_at limit :n for update skip locked)"
                " returning id, severity, title, body, target_type, target_id, created_at"),
                {"sev": allowed, "h": settings.NOTIFY_MAX_AGE_HOURS, "n": limit}).mappings()]
            titles = {r["id"]: _title(c, r["target_type"], r["target_id"]) for r in rows}
    except Exception as e:  # noqa: BLE001 — нет сети до БД: попробуем в следующий раз
        log.warning("Уведомления в Telegram: %s", e)
        return 0
    sent = 0
    for r in sorted(rows, key=lambda x: (SEVERITY.index(x["severity"]) if x["severity"] in SEVERITY else 9, x["created_at"])):
        try:
            for chat in chats():
                _send(chat, message(r, titles.get(r["id"])))
            sent += 1
        except Exception as e:  # noqa: BLE001 — не ушло: снять пометку, повторим позже
            log.warning("Уведомление %s не отправлено: %s", r["id"], e)
            try:
                with control._eng().begin() as c:
                    c.execute(text(f"update {control._t('alerts')} set sent_to_bot = false where id = :id"), {"id": r["id"]})
            except Exception:  # noqa: BLE001
                pass
    return sent


def test() -> str:
    """Пробное сообщение — проверить токен и чат."""
    if not settings.NOTIFY_BOT_TOKEN or not chats():
        return "Не заданы NOTIFY_BOT_TOKEN и NOTIFY_CHAT_ID в tg/.env"
    for chat in chats():
        _send(chat, "✅ <b>СЕРПІН</b>: бот уведомлений подключён. Сюда будут приходить срочные и важные уведомления раннего предупреждения.")
    return f"Пробное сообщение отправлено в {len(chats())} чат(а)."
