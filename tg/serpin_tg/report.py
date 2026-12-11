"""Отчёт по собранному: data/results/<время>/report.xlsx (ссылки кликабельны), messages.jsonl, summary.txt."""
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from serpin_tg.context import message_link, person_label
from serpin_tg.models import Channel, JoinQueue, Message, Person
from serpin_tg.settings import settings

CLASS_RU = {"invest_call": "Призыв вложить", "recruit_call": "Вербовка", "referral": "Реферальная ссылка", "reward_claim": "Заявление о выплатах",
            "victim_complaint": "Жалоба пострадавшего", "neutral": "Нейтральное"}
STATUS_RU = {"pending": "не обработано", "skipped": "отсеяно фильтром", "queued": "ждёт AI", "done": "разобрано AI"}
TYPE_RU = {"channel": "канал", "supergroup": "супергруппа", "group": "группа", "private": "личный чат"}
HEAD = ["Дата (UTC)", "Чат", "Ссылка", "Автор", "Текст", "Статус", "Класс AI", "Уверенность", "Признаки и цитаты", "Слова словаря", "Вложение",
        "Ответ на", "Движок"]


def rows(db: Session) -> list[dict]:
    channels = {c.id: c for c in db.scalars(select(Channel))}
    persons = {p.id: p for p in db.scalars(select(Person))}
    out = []
    for x in db.scalars(select(Message).order_by(Message.date.desc())):
        c, p = channels[x.channel_id], persons.get(x.sender_person_id)
        status = "служебное" if x.service_action else STATUS_RU.get(x.filter_status, x.filter_status)
        done = x.filter_status == "done"
        out.append({"message_id": x.id, "date": x.date.strftime("%Y-%m-%d %H:%M"), "channel": c.title, "channel_username": c.username,
                    "link": message_link(c, x.tg_message_id), "tg_message_id": x.tg_message_id,
                    "author": person_label(p) if p else (x.post_author or ""), "text": x.text or (x.service_action or ""), "status": status,
                    "ai_class": x.msg_class if done else None, "ai_confidence": x.class_confidence if done else None, "signs": x.ai_signs or {},
                    "dictionary": x.matched_keywords or [], "attachment": (x.extra or {}).get("media"), "reply_to": x.reply_to_msg_id,
                    "engine": x.ai_engine, "views": x.views, "forwards": x.forwards, "extra": x.extra})
    return out


def build(db: Session, top: int = 15) -> tuple[Path, str]:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    data = rows(db)
    channels = list(db.scalars(select(Channel)))
    links = [(q.target, q.reason, q.created_at.strftime("%Y-%m-%d %H:%M")) for q in db.scalars(select(JoinQueue).order_by(JoinQueue.id))]
    out = settings.path(settings.RESULTS_DIR) / datetime.now().strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    with (out / "messages.jsonl").open("w", encoding="utf-8") as f:
        for r in data:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")

    wb = Workbook()

    def sheet(ws, items):
        ws.append(HEAD)
        for r in items:
            ws.append([r["date"], r["channel"], r["link"] or "нет ссылки", r["author"], r["text"][:32000], r["status"],
                       CLASS_RU.get(r["ai_class"], "") if r["ai_class"] else "", r["ai_confidence"],
                       "; ".join(f"{k}: «{v}»" for k, v in r["signs"].items()), ", ".join(r["dictionary"]), r["attachment"] or "",
                       r["reply_to"] or "", r["engine"] or ""])
            if r["link"]:
                cell = ws.cell(row=ws.max_row, column=3)
                cell.hyperlink, cell.style = r["link"], "Hyperlink"
        for col, w in zip("ABCDEFGHIJKLM", (16, 24, 34, 18, 80, 16, 20, 11, 50, 24, 10, 10, 16)):
            ws.column_dimensions[col].width = w
        for c in ws[1]:
            c.font = Font(bold=True)
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
            row[0].alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    flagged = [r for r in data if r["ai_class"] and r["ai_class"] != "neutral"]
    ws = wb.active
    ws.title = "Подозрительные"
    sheet(ws, flagged)
    sheet(wb.create_sheet("Отправлено в AI"), [r for r in data if r["status"] in ("разобрано AI", "ждёт AI")])
    sheet(wb.create_sheet("Все сообщения"), data)
    ws = wb.create_sheet("Чаты")
    ws.append(["Чат", "Тип", "Ссылка", "Участников", "Собрано", "Отсеяно", "Ждёт AI", "Разобрано AI", "Подозрительных"])
    per = Counter((r["channel"], r["status"]) for r in data)
    flag = Counter(r["channel"] for r in flagged)
    for c in channels:
        url = f"https://t.me/{c.username}" if c.username else None
        ws.append([c.title, TYPE_RU.get(c.type, c.type), url or "закрытый", c.participants_count, sum(v for (ch, _), v in per.items() if ch == c.title),
                   per[(c.title, "отсеяно фильтром")], per[(c.title, "ждёт AI")], per[(c.title, "разобрано AI")], flag[c.title]])
        if url:
            ws.cell(row=ws.max_row, column=3).hyperlink = url
    ws = wb.create_sheet("Найденные ссылки")
    ws.append(["Цель", "Где найдена", "Когда"])
    for row in links:
        ws.append(list(row))
    wb.save(out / "report.xlsx")

    st = Counter(r["status"] for r in data)
    cls = Counter(CLASS_RU[r["ai_class"]] for r in flagged)
    lines = [f"Отчёт {out.name}", f"Чатов: {len(channels)}, сообщений: {len(data)}",
             "Статусы: " + ", ".join(f"{k} {v}" for k, v in st.most_common()),
             "Подозрительные по AI: " + (", ".join(f"{k} {v}" for k, v in cls.most_common()) or "нет"), ""]
    for r in sorted(flagged, key=lambda r: (-len(r["signs"]), -(r["ai_confidence"] or 0)))[:top]:
        lines.append(f"- {r['date']} «{r['channel']}» · {CLASS_RU[r['ai_class']]} ({r['ai_confidence']}) · {', '.join(r['signs']) or 'без признаков'}\n"
                     f"  {r['link'] or 'ссылки нет (обычная группа)'}\n  {r['text'][:160]}")
    text = "\n".join(lines)
    (out / "summary.txt").write_text(text, encoding="utf-8")
    return out, text
