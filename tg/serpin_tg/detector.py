"""Совпадения со словарём признаков (таблица keywords)."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from serpin_tg.models import Keyword


def load_keywords(db: Session) -> list[dict]:
    items = []
    for k in db.scalars(select(Keyword).where(Keyword.status == "active")):
        item = {"id": k.id, "term": k.term, "sign_code": k.sign_code, "weight": k.weight, "rx": None}
        if k.is_regex:
            try:
                item["rx"] = re.compile(k.term, re.I)
            except re.error:
                continue  # ошибочное выражение не должно останавливать сбор
        items.append(item)
    return items


def detect(text: str | None, keywords: list[dict]) -> dict:
    low = (text or "").lower()
    hits = [k for k in keywords if (k["rx"].search(low) if k["rx"] else k["term"].lower() in low)]
    return {"matched": [k["term"] for k in hits], "ids": [k["id"] for k in hits],
            "signs": sorted({k["sign_code"] for k in hits}, key=lambda c: int(c[1:])), "weight": sum(k["weight"] for k in hits)}
