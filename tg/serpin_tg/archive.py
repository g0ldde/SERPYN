"""Сырой архив «как получено»: data/archive/<вид>/ГГГГ-ММ-ДД.jsonl, одна запись на строку, только дописывание.

Отдельно от БД: по нему можно переразобрать данные новым фильтром или промптом и передать на разметку.
"""
import json
import threading
from datetime import date, datetime
from pathlib import Path

from serpin_tg.settings import settings

_lock = threading.Lock()


def _default(o):
    return o.isoformat() if isinstance(o, (datetime, date)) else str(o)


def append_many(kind: str, records: list[dict]) -> Path | None:
    if not records:
        return None
    folder = settings.path(settings.ARCHIVE_DIR) / kind
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.utcnow():%Y-%m-%d}.jsonl"
    stamp = datetime.utcnow().isoformat(timespec="seconds")
    lines = "".join(json.dumps({"saved_at": stamp, **r}, ensure_ascii=False, default=_default) + "\n" for r in records)
    with _lock, path.open("a", encoding="utf-8") as f:
        f.write(lines)
    return path


def append(kind: str, record: dict) -> Path | None:
    return append_many(kind, [record])
