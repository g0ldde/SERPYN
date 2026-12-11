"""Раннее предупреждение (ТЗ п. 4): правила-скрипты по собранным данным, без AI.

Каждое правило даёт уведомление с постоянным ключом (key): одно и то же событие не создаётся дважды.
Уведомления сначала сохраняются локально (mirror.outbox), затем уходят на сервер (таблица alerts в схеме serpin_tg):
их видит сайт и читает бот (sent_to_bot). Нет связи — уйдут, когда она появится.
Сообщения, которые сотрудник отметил как «ошибка AI», в правилах не учитываются.
Формулировки — признаки, а не обвинения: «выявлены признаки…», «резкий рост…».
"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from serpin_tg import control, mirror
from serpin_tg.models import Channel, ChannelSnapshot, Identifier, IdentifierOccurrence, JoinQueue, Message
from serpin_tg.settings import settings

log = logging.getLogger("serpin.alerts")
SUSPICIOUS = ("invest_call", "recruit_call", "reward_claim", "referral", "victim_complaint")
KEY_SIGNS = ("S1", "S3", "S4")
SHARED_KINDS = ("wallet", "phone", "card", "referral_link", "referral_code", "domain", "email", "bin")
KIND_RU = {"wallet": "криптокошелёк", "phone": "телефон", "card": "номер карты", "referral_link": "реферальная ссылка",
           "referral_code": "реферальный код", "domain": "домен", "email": "e-mail", "bin": "БИН"}


BURST_DAYS = 7  # за сколько дней назад искать всплески: обрыв связи или поздний разбор AI не должны их скрыть
KZ = timedelta(hours=5)


def bursts(msgs: list[Message], now: datetime) -> list[list[Message]]:
    """Сутки, за которые набралось ≥ALERT_BURST публикаций, за последние BURST_DAYS. Каждая публикация — в одном всплеске."""
    out, win = [], []
    for m in sorted((m for m in msgs if m.date and now - timedelta(days=BURST_DAYS) <= m.date <= now + timedelta(hours=1)), key=lambda m: m.date):
        if out and m.date < out[-1][0].date + timedelta(days=1):
            out[-1].append(m)
            continue
        win = [x for x in win if x.date > m.date - timedelta(days=1)] + [m]
        if len(win) >= settings.ALERT_BURST:
            out.append(win)
            win = []
    return out


def _week(dt: datetime) -> str:
    y, w, _ = dt.isocalendar()
    return f"{y}-W{w:02d}"


def _url(ch: Channel | None, tg_id: int) -> str | None:
    return f"https://t.me/{ch.username}/{tg_id}" if ch is not None and ch.username else None


def _ev(ch: Channel | None, msgs: list[Message], n: int = 5) -> list[dict]:
    return [{"message_id": m.id, "url": _url(ch, m.tg_message_id), "date": m.date.isoformat() if m.date else None} for m in msgs[:n]]


def local_rules(db: Session, now: datetime | None = None, refuted: set[int] = frozenset()) -> list[dict]:
    """Правила по локальной базе (Telegram и WhatsApp). Возвращает уведомления (ещё не сохранённые). now — UTC, как время в базе."""
    now = now or datetime.utcnow()
    out: list[dict] = []
    chans = {c.id: c for c in db.scalars(select(Channel))}

    def add(key, type_, severity, title, body, cid=None, evidence=None, target_type="channel"):
        out.append({"key": key, "type": type_, "severity": severity, "title": title[:300], "body": body,
                    "target_type": target_type if cid is not None else None, "target_id": cid, "evidence": evidence or []})

    susp = list(db.scalars(select(Message).where(Message.msg_class.in_(SUSPICIOUS)).order_by(Message.date.desc())))
    by_ch: dict[int, list[Message]] = defaultdict(list)
    for m in susp:
        if m.id in refuted:
            continue
        by_ch[m.channel_id].append(m)

    for cid, msgs in by_ch.items():
        ch, title = chans.get(cid), (chans[cid].title if cid in chans else f"чат #{cid}")
        # 1. признаки пирамиды: ≥3 признаков S, из них ≥1 ключевой
        signs: dict[str, Message] = {}
        for m in msgs:
            for code in (m.ai_signs or {}):
                signs.setdefault(code, m)
        if len(signs) >= 3 and any(c in signs for c in KEY_SIGNS):
            codes = sorted(signs, key=lambda c: int(c[1:]) if c[1:].isdigit() else 99)
            add(f"pyramid:{cid}", "pyramid_signs", "critical", f"«{title}»: признаки финансовой пирамиды выявлены",
                f"Признаки {', '.join(codes)} ({len(codes)} из 10), из них ключевые: {', '.join(c for c in codes if c in KEY_SIGNS)}. "
                "Автоматический вывод — требует проверки сотрудником.", cid, _ev(ch, list(signs.values())))
        # 2. массовое появление рекламных публикаций: ≥ALERT_BURST за сутки
        for day in bursts([m for m in msgs if m.msg_class != "victim_complaint"], now):
            add(f"burst:{cid}:{day[0].date + KZ:%Y-%m-%d}", "posts_burst", "high", f"«{title}»: массовые публикации с признаками",
                f"За сутки с {day[0].date + KZ:%d.%m %H:%M} (Астана) — {len(day)} публикаций с признаками (порог {settings.ALERT_BURST}).", cid, _ev(ch, day))
        # 3. жалобы пострадавших
        victims = [m for m in msgs if m.msg_class == "victim_complaint"]
        if len(victims) >= 2:
            add(f"victims:{cid}", "victim_complaints", "high", f"«{title}»: жалобы возможных пострадавших ({len(victims)})",
                "Сообщения о невыплатах или обмане (класс «жалоба пострадавшего»).", cid, _ev(ch, victims))

    # 4. резкое увеличение количества участников за 7 дней
    week_ago = now - timedelta(days=7)
    snaps: dict[int, list[ChannelSnapshot]] = defaultdict(list)
    for s in db.scalars(select(ChannelSnapshot).where(ChannelSnapshot.captured_at >= week_ago).order_by(ChannelSnapshot.captured_at)):
        if s.participants_count:
            snaps[s.channel_id].append(s)
    for cid, pts in snaps.items():
        a, b = pts[0].participants_count, pts[-1].participants_count
        if len(pts) >= 2 and a and (b - a) / a >= settings.ALERT_GROWTH:
            title = chans[cid].title if cid in chans else f"чат #{cid}"
            add(f"growth:{cid}:{_week(now)}", "members_growth", "critical", f"«{title}»: резкий рост участников",
                f"{a} → {b} (+{(b - a) / a:.0%}) с {pts[0].captured_at:%d.%m} по {pts[-1].captured_at:%d.%m}.", cid)

    # 5. одинаковые реквизиты в разных чатах (ТЗ п. 4.3) — только если хотя бы в одном из них есть признаки
    risky = set(by_ch)
    from serpin_tg.sites import host_of  # здесь, а не вверху: sites сам импортирует alerts
    occ: dict[int, set[int]] = defaultdict(set)
    rows = db.execute(select(IdentifierOccurrence.identifier_id, IdentifierOccurrence.channel_id, Message.channel_id)
                      .outerjoin(Message, Message.id == IdentifierOccurrence.message_id)).all()
    for iid, c1, c2 in rows:
        if c1 or c2:
            occ[iid].add(c1 or c2)
    idents = {i.id: i for i in db.scalars(select(Identifier).where(Identifier.kind.in_(SHARED_KINDS)))}
    for iid, cids in occ.items():
        i = idents.get(iid)
        if i is None or len(cids) < 2 or not (cids & risky):
            continue
        if i.kind == "domain" and host_of(i.value_normalized) is None:
            continue  # Zoom, YouTube, Instagram… есть у всех: общий сервис — не связь между проектами
        names = ", ".join(f"«{chans[c].title}»" for c in sorted(cids)[:5] if c in chans)
        add(f"shared:{iid}", "shared_identifier", "high", f"Один {KIND_RU.get(i.kind, i.kind)} в {len(cids)} чатах",
            f"{i.value_normalized} встречается в: {names}. Возможна связь между проектами.", iid, target_type="identifier")

    # 6. резкий рост реферальных ссылок: за неделю ≥3 новых и вдвое больше, чем неделей раньше
    refs = list(db.scalars(select(Identifier).where(Identifier.kind.in_(("referral_link", "referral_code")),
                                                    Identifier.first_seen >= now - timedelta(days=14))))
    new = sum(1 for r in refs if r.first_seen >= week_ago)
    old = len(refs) - new
    if new >= 3 and new >= 2 * max(old, 1):
        add(f"refs:{_week(now)}", "referral_growth", "high", f"Резкий рост реферальных ссылок: {new} новых за неделю",
            f"Неделей раньше: {old}. Новые ссылки — в разделе «Реквизиты».", None)

    # 7. создание большого количества новых групп: ≥3 новых ссылок на чаты из одного источника за неделю
    found: dict[int, list[JoinQueue]] = defaultdict(list)
    for q in db.scalars(select(JoinQueue).where(JoinQueue.created_at >= week_ago, JoinQueue.source_channel_id.is_not(None))):
        found[q.source_channel_id].append(q)
    for cid, qs in found.items():
        if len(qs) >= 3:
            title = chans[cid].title if cid in chans else f"чат #{cid}"
            add(f"newgroups:{cid}:{_week(now)}", "new_groups", "info", f"«{title}» ссылается на {len(qs)} новых чатов",
                "Новые группы и каналы за неделю: " + ", ".join(q.target for q in qs[:8]) + ". Они поставлены в очередь сбора.", cid)
    return out


def server_rules(conn) -> list[dict]:
    """Правила по данным сайта: проект сразу на нескольких площадках, предупреждения регулятора."""
    t = control._t
    out = []
    plat = defaultdict(set)
    for pid, tt, tid, sp in conn.execute(text(
            f"select l.project_id, l.target_type, l.target_id, s.platform from {t('project_links')} l "
            f"left join {t('social_sources')} s on l.target_type = 'social' and s.id = l.target_id")):
        if tt == "channel":
            plat[pid].add("telegram")
        elif tt == "social" and sp:
            plat[pid].add(sp)
    names = dict(conn.execute(text(f"select id, name from {t('projects')}")).all())
    for pid, ps in plat.items():
        if len(ps) >= 2 and pid in names:
            out.append({"key": f"platforms:{pid}:{len(ps)}", "type": "multi_platform", "severity": "high",
                        "title": f"Проект «{names[pid]}» на {len(ps)} площадках", "body": "Площадки: " + ", ".join(sorted(ps)) + ".",
                        "target_type": "project", "target_id": pid, "evidence": []})
    for rid, tt, tid, reg, subj in conn.execute(text(
            f"select id, target_type, target_id, registry, subject from {t('registry_checks')} where status = 'warning'")):
        out.append({"key": f"registry:{rid}", "type": "registry_warning", "severity": "critical",
                    "title": f"«{subj or 'объект'}» в списке предупреждений ({reg})",
                    "body": "Результат проверки по реестру: сведения в списке предупреждений регулятора.",
                    "target_type": tt, "target_id": tid, "evidence": [{"registry_check_id": rid}]})
    return out


def save(alerts: list[dict]) -> int:
    """Новые уведомления — на сервер; уже существующие ключи не трогаются (статус, отметки сотрудников сохраняются)."""
    if not alerts or not control.enabled():
        return 0
    import json
    with control._eng().begin() as c:
        n = 0
        for a in alerts:
            r = c.execute(text(
                f"insert into {control._t('alerts')} (key, type, severity, title, body, target_type, target_id, evidence, created_by) "
                "values (:key, :type, :severity, :title, :body, :target_type, :target_id, cast(:evidence as jsonb), 'сборщик') "
                "on conflict (key) do nothing"), {**a, "evidence": json.dumps(a.get("evidence") or [], ensure_ascii=False, default=str)})
            n += r.rowcount or 0
        return n


def flush() -> int:
    """Неотправленные уведомления — на сервер. Выявленные давно (не было связи) получают пометку, когда это было."""
    items = mirror.outbox_unsent()
    if not items or not control.enabled():
        return 0
    for a in items:
        at = datetime.fromisoformat(a.pop("found_at"))
        if datetime.now(timezone.utc) - at > timedelta(hours=1):
            a["body"] = f"{a.get('body') or ''}\nВыявлено {at.replace(tzinfo=None) + KZ:%d.%m.%Y %H:%M} (Астана), отправлено с задержкой: не было связи с базой.".strip()
    n = save(items)
    mirror.outbox_sent([a["key"] for a in items])
    return n


def run(db: Session) -> int:
    """Все правила; возвращает, сколько новых уведомлений появилось на сервере. Ошибка сети не мешает сбору."""
    items = local_rules(db, refuted=mirror.refuted())
    try:
        if control.enabled():
            with control._eng().connect() as c:
                items += server_rules(c)
    except Exception as e:  # noqa: BLE001 — таблиц сайта ещё нет или нет сети
        log.warning("Правила по данным сайта пропущены: %s", e)
    mirror.outbox_add(items)
    try:
        return flush()
    except Exception as e:  # noqa: BLE001
        log.warning("Уведомления сохранены локально, уйдут на сервер позже: %s", e)
        return 0
