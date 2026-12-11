"""Обработка: фильтр (скрипт) → очередь → AI. AI вызывается только для сообщений, прошедших фильтр.

AI_PROVIDER:
  manual — очередь ждёт разметки в Claude Code (команды ai-export / ai-import, навык /classify-messages);
  claude — Claude API по ANTHROPIC_API_KEY, пакетами с контекстом;
  rules  — без AI, правила из filter.py.
Признак S1–S10 сохраняется, только если его цитата дословно есть в тексте сообщения.
"""
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from serpin_tg import archive, context, tagging
from serpin_tg.detector import load_keywords
from serpin_tg.filter import normalize, passes_prefilter, rules_classify
from serpin_tg.keywords import SIGNS
from serpin_tg.models import Channel, Message
from serpin_tg.settings import ROOT, settings

log = logging.getLogger("serpin.ai")
PROMPT = ROOT / "prompts" / "message_classify.md"
CLASSES = ("invest_call", "recruit_call", "referral", "reward_claim", "victim_complaint", "neutral")


def provider() -> str:
    if settings.AI_PROVIDER == "claude" and settings.ANTHROPIC_API_KEY:
        return "claude"
    return "rules" if settings.AI_PROVIDER == "rules" else "manual"


# ── Фильтр ──────────────────────────────────────────────────────────────────
def run_filter(db: Session, keywords: list[dict] | None = None, limit: int = 5000) -> dict:
    """pending → skipped (бытовое, msg_class=neutral) или queued (к AI)."""
    keywords = keywords if keywords is not None else load_keywords(db)
    rows = list(db.scalars(select(Message).where(Message.filter_status == "pending").order_by(Message.id).limit(limit)))
    queued = 0
    for x in rows:
        if passes_prefilter(x.text, keywords):
            x.filter_status = "queued"
            queued += 1
        else:
            x.filter_status, x.msg_class = "skipped", "neutral"
    return {"checked": len(rows), "queued": queued, "skipped": len(rows) - queued}


def queued(db: Session, limit: int | None = None) -> list[Message]:
    """Очередь на анализ: сначала Telegram, потом WhatsApp; внутри площадки — новые первыми.
    В каждом пакете WhatsApp гарантирована доля AI_WA_SHARE (если там есть сообщения), остаток — Telegram;
    если одной площадке столько не нужно, место отдаётся другой. Так AI не уходит целиком на Telegram."""
    from serpin_tg.models import Channel
    q = (select(Message).join(Channel, Channel.id == Message.channel_id).where(Message.filter_status == "queued")
         .order_by(Message.date.desc(), Message.id.desc()))
    tg = list(db.scalars(q.where(Channel.platform != "whatsapp")))
    wa = list(db.scalars(q.where(Channel.platform == "whatsapp")))
    if not limit:
        return tg + wa
    wa_n = min(len(wa), max(1 if wa else 0, round(limit * settings.AI_WA_SHARE)))
    tg_n = min(len(tg), limit - wa_n)
    wa_n = min(len(wa), limit - tg_n)
    return tg[:tg_n] + wa[:wa_n]


# ── Проверка цитат и запись решений ─────────────────────────────────────────
def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    q = _squash(quote).strip("«»\"'.… ")
    return len(q) >= 3 and (q in _squash(text) or normalize(q) in normalize(text))


def apply(db: Session, x: Message, msg_class: str, confidence: float, signs: dict[str, str], engine: str) -> dict:
    if msg_class == "neutral":
        signs = {}  # «без признаков» и признаки вместе противоречат друг другу
    kept = {c: q for c, q in signs.items() if c in SIGNS and quote_in_text(q, x.text)}
    x.msg_class, x.class_confidence, x.ai_signs = msg_class, round(confidence, 2), kept or None
    x.ai_engine, x.ai_analyzed_at, x.filter_status = engine, datetime.utcnow(), "done"
    set_tags(db, x)
    c = db.get(Channel, x.channel_id)
    return {"message_id": x.id, "channel": c.username or c.title, "tg_message_id": x.tg_message_id, "url": context.message_link(c, x.tg_message_id),
            "text": x.text, "msg_class": msg_class, "confidence": x.class_confidence, "signs": kept, "dropped_signs": len(signs) - len(kept),
            "engine": engine}


def set_tags(db: Session, x: Message) -> None:
    """Теги и категория по справочникам БД — скриптом (tagging.py)."""
    from serpin_tg.models import Identifier, IdentifierOccurrence
    kinds = set()
    for kind, value in db.execute(select(Identifier.kind, Identifier.value_normalized)
                                  .join(IdentifierOccurrence, IdentifierOccurrence.identifier_id == Identifier.id)
                                  .where(IdentifierOccurrence.message_id == x.id)):
        kinds.add(kind)
        if value.startswith("https://t.me/+"):
            kinds.add("invite")
    x.tags = tagging.tags_for(x.text, kinds) or None
    x.category = tagging.category_for(x.msg_class, x.ai_signs, x.tags or [], x.text)


def retag(db: Session) -> dict:
    """Пересчитать теги и категории у всех проверенных сообщений (после правки словаря тегов)."""
    rows = list(db.scalars(select(Message).where(Message.filter_status == "done")))
    for x in rows:
        set_tags(db, x)
    # города — у всех сообщений и чатов
    from serpin_tg.extract import extract
    from serpin_tg.store import Store
    for x in db.scalars(select(Message).where(Message.service_action.is_(None), Message.text != "")):
        x.city = tagging.city_for(x.text, [v for k, v in extract(x.text).identifiers if k == "phone"])
    db.flush()
    st = Store(db, [])
    cities = {c.title: st.channel_city(c.id) for c in db.scalars(select(Channel))}
    from collections import Counter
    return {"messages": len(rows), "categories": dict(Counter(x.category for x in rows if x.category)),
            "tags": dict(Counter(t for x in rows for t in (x.tags or []))),
            "message_cities": dict(Counter(x.city for x in db.scalars(select(Message).where(Message.city.is_not(None))))),
            "channel_cities": cities}


# ── Claude API ─────────────────────────────────────────────────────────────
class _Sign(BaseModel):
    code: str = Field(pattern=r"^S([1-9]|10)$")
    quote: str


class _Item(BaseModel):
    i: int
    msg_class: str
    confidence: float = Field(ge=0, le=1)
    lang: str = "other"
    signs: list[_Sign] = []


class _Batch(BaseModel):
    results: list[_Item]


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["results"],
          "properties": {"results": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["i", "msg_class", "confidence", "lang", "signs"],
              "properties": {"i": {"type": "integer"}, "msg_class": {"type": "string", "enum": list(CLASSES)}, "confidence": {"type": "number"},
                             "lang": {"type": "string", "enum": ["ru", "kk", "mixed", "other"]},
                             "signs": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["code", "quote"],
                                                                  "properties": {"code": {"type": "string", "enum": list(SIGNS)},
                                                                                 "quote": {"type": "string"}}}}}}}}}


def call_claude(system: str, user: str, attempts: int = 5) -> dict:
    """Структурированный ответ, кеш системного промпта, паузы при 429/529."""
    import anthropic

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, max_retries=0)
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = client.messages.create(
                model=settings.CLAUDE_MODEL_FAST, max_tokens=8000,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": user}])
            if resp.stop_reason == "refusal":
                raise RuntimeError("Claude отказался обрабатывать пакет")
            return json.loads(next(b.text for b in resp.content if b.type == "text"))
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as e:
            last = e
            time.sleep(min(60, 2 ** attempt))
        except (json.JSONDecodeError, StopIteration) as e:
            last = e
    raise RuntimeError(f"Claude недоступен: {last}")


def build_prompt(db: Session, rows: list[Message]) -> str:
    """Профили чатов один раз на пакет + сообщения с цепочкой ответов."""
    chats, lines = {}, []
    for n, x in enumerate(rows):
        if x.channel_id not in chats:
            chats[x.channel_id] = context.profile_text(context.chat_profile(db, x.channel_id))
        item = context.message_item(db, x)
        item.pop("id")
        item["text"] = item["text"][:2000]
        lines.append(json.dumps({"i": n, **item}, ensure_ascii=False))
    head = "".join(f'<chat id="{cid}">\n{text}\n</chat>\n' for cid, text in chats.items())
    return head + "<messages>\n" + "\n".join(lines) + "\n</messages>"


def process(db: Session, limit: int = 500) -> dict:
    """Разбирает очередь выбранным провайдером. В режиме manual ничего не делает."""
    engine = provider()
    if engine == "manual":
        return {"engine": engine, "queued": len(queued(db))}
    rows = queued(db, limit)
    keywords = load_keywords(db)
    decisions, fallback = [], 0
    if engine == "rules":
        for x in rows:
            r = rules_classify(x.text, keywords)
            decisions.append(apply(db, x, r["msg_class"], r["confidence"], r["quotes"], "rules"))
    else:
        system = PROMPT.read_text(encoding="utf-8")
        for start in range(0, len(rows), settings.AI_BATCH):
            chunk = rows[start:start + settings.AI_BATCH]
            parsed: dict[int, _Item] = {}
            for _ in range(2):
                try:
                    parsed = {r.i: r for r in _Batch.model_validate(call_claude(system, build_prompt(db, chunk))).results}
                    break
                except ValidationError as e:
                    log.warning("Ответ не прошёл схему: %s", e)
            for n, x in enumerate(chunk):
                r = parsed.get(n)
                if r is None or r.msg_class not in CLASSES:
                    fallback += 1
                    rr = rules_classify(x.text, keywords)
                    decisions.append(apply(db, x, rr["msg_class"], rr["confidence"], rr["quotes"], "rules (нет ответа AI)"))
                else:
                    decisions.append(apply(db, x, r.msg_class, r.confidence, {s.code: s.quote for s in r.signs}, settings.CLAUDE_MODEL_FAST))
    archive.append_many("ai_decisions", decisions)
    return {"engine": engine, "processed": len(decisions), "fallback": fallback, "queued": len(queued(db))}


# ── Ручной пакет для Claude Code ─────────────────────────────────────────────
def export_batch(db: Session, path: Path, limit: int = 100) -> int:
    rows = queued(db, limit)
    chats = {}
    with path.open("w", encoding="utf-8") as f:
        for x in rows:
            chats.setdefault(str(x.channel_id), context.chat_profile(db, x.channel_id))
            f.write(json.dumps(context.message_item(db, x), ensure_ascii=False) + "\n")
    path.with_suffix(".chats.json").write_text(json.dumps(chats, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(rows)


def import_batch(db: Session, path: Path, engine: str = "claude-code") -> dict:
    """Строки: {"id", "msg_class", "confidence", "lang", "signs": [{"code", "quote"}]}."""
    decisions, errors = [], []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
            item = _Item.model_validate({**raw, "i": n})
            x = db.get(Message, int(raw["id"]))
        except (ValidationError, json.JSONDecodeError, KeyError, ValueError, TypeError) as e:
            errors.append(f"строка {n}: {str(e)[:120]}")
            continue
        if x is None or item.msg_class not in CLASSES:
            errors.append(f"строка {n}: нет сообщения {raw.get('id')} или неизвестный класс")
            continue
        decisions.append(apply(db, x, item.msg_class, item.confidence, {s.code: s.quote for s in item.signs}, engine))
    archive.append_many("ai_decisions", decisions)
    return {"imported": len(decisions), "dropped_signs": sum(d["dropped_signs"] for d in decisions), "errors": errors, "queued": len(queued(db))}
