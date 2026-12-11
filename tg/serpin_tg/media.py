"""Фото и видео из сообщений с признаками (ТЗ п. 2.6: «скриншоты и иные доступные материалы»).

Скачиваются только вложения сообщений, которые AI отнёс к подозрительным классам, не больше MEDIA_MAX_MB каждое.
Файл сохраняется локально (MEDIA_DIR) и, если задан SUPABASE_SERVICE_KEY, — в закрытое хранилище serpin-media
с записью в таблицу media (target_type='message'): сайт показывает его в публикации и в досье канала.
Отпечаток sha256 нужен для поиска одинаковых визуальных материалов в разных чатах (ТЗ п. 4.3).
"""
import hashlib
import logging
import urllib.error
import urllib.request
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from serpin_tg import control
from serpin_tg.models import Channel, Message
from serpin_tg.settings import settings

log = logging.getLogger("serpin.media")
SUSPICIOUS = ("invest_call", "recruit_call", "reward_claim", "referral", "victim_complaint")
KINDS = ("photo", "video", "document")  # стикеры, голосовые и кружки не нужны
BUCKET = "serpin-media"


def pending(db: Session, limit: int, platform: str = "telegram") -> list[tuple]:
    """(id, tg_id чата, тип чата, id сообщения, вид вложения) — ещё не скачанные. Telegram и WhatsApp скачиваются каждый своим клиентом."""
    out = []
    q = (select(Message, Channel).join(Channel, Channel.id == Message.channel_id)
         .where(Message.msg_class.in_(SUSPICIOUS), Channel.platform == platform).order_by(Message.date.desc()))
    for m, c in db.execute(q):
        ex = m.extra or {}
        if ex.get("media") in KINDS and "media_saved" not in ex and c.tg_id:
            out.append((m.id, c.tg_id, c.type, m.tg_message_id, ex["media"]))
            if len(out) >= limit:
                break
    return out


def mark(db: Session, mid: int, info: dict) -> None:
    m = db.get(Message, mid)
    if m is None:
        return
    m.extra = {**(m.extra or {}), "media_saved": info}
    flag_modified(m, "extra")


def _upload(path: str, data: bytes, mime: str) -> None:
    req = urllib.request.Request(f"{settings.SUPABASE_URL.rstrip('/')}/storage/v1/object/{BUCKET}/{path}", data=data, method="POST",
                                 headers={"apikey": settings.SUPABASE_SERVICE_KEY, "Authorization": f"Bearer {settings.SUPABASE_SERVICE_KEY}",
                                          "Content-Type": mime or "application/octet-stream", "x-upsert": "true"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"хранилище ответило {e.code}: {e.read().decode('utf-8', 'replace')[:200]}") from None


def _kind(mime: str) -> str:
    return "image" if mime.startswith("image/") else "video" if mime.startswith("video/") else "file"


def store(mid: int, data: bytes, ext: str, mime: str, name: str | None) -> dict:
    """Сохраняет файл локально и на сервере. Возвращает то, что пишется в extra.media_saved."""
    with control_session() as db:
        m = db.get(Message, mid)
        c = db.get(Channel, m.channel_id)
        wa = c.platform == "whatsapp"
        rel = f"{'wa' if wa else 'tg'}/{c.id}/{m.tg_message_id}{ext or ''}"
        local = settings.path(settings.MEDIA_DIR) / rel
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
        info = {"local": str(Path(settings.MEDIA_DIR) / rel), "size": len(data), "mime": mime, "sha256": hashlib.sha256(data).hexdigest()}
        caption = f"Автоматически из {'WhatsApp' if wa else 'Telegram'}: «{c.title}», сообщение от {m.date:%d.%m.%Y %H:%M}"
        title, mdate = c.title, m.date
    # в хранилище — только то, что оно принимает (фото, видео, PDF); остальное остаётся локально
    allowed = mime.split("/")[0] in ("image", "video") or mime == "application/pdf"
    if allowed and _server():
        info["send"] = {"path": rel, "name": name or Path(rel).name, "caption": caption}
        try:
            _send(mid, info, data)
        except Exception as e:  # noqa: BLE001 — локальная копия уже есть; ошибка видна в extra.media_saved
            log.warning("Файл %s не отправлен на сервер: %s", rel, e)
            info["upload_error"] = str(e)[:200]
    with control_session() as db:
        mark(db, mid, info)
    log.debug("сохранён %s («%s», %s)", rel, title, mdate)
    return info


def _server() -> bool:
    return bool(control.enabled() and settings.SUPABASE_URL and settings.SUPABASE_SERVICE_KEY)


def _send(mid: int, info: dict, data: bytes) -> None:
    """Файл — в хранилище, запись — в таблицу media. Повтор безопасен: файл перезапишется, вторая запись не появится."""
    s = info["send"]
    _upload(s["path"], data, info["mime"])
    with control._eng().begin() as conn:
        conn.execute(text(
            f"insert into {control._t('media')} (target_type, target_id, kind, path, name, mime, size, caption, created_by) "
            "select 'message', :mid, :kind, :path, :name, :mime, :size, :caption, 'сборщик' "
            f"where not exists (select 1 from {control._t('media')} where target_type = 'message' and target_id = :mid and path = :path)"),
            {"mid": mid, "kind": _kind(info["mime"]), "path": s["path"], "name": s["name"], "mime": info["mime"], "size": info["size"], "caption": s["caption"]})
    info["storage"] = s["path"]
    info.pop("send", None)
    info.pop("upload_error", None)


def retry_uploads(platform: str, limit: int = 50) -> int:
    """Файлы, которые сохранились локально, но не дошли до сервера (был обрыв), — отправить ещё раз."""
    if not _server():
        return 0
    with control_session() as db:
        todo = [(m.id, m.extra["media_saved"]) for m in db.scalars(
                    select(Message).join(Channel, Channel.id == Message.channel_id).where(Message.msg_class.in_(SUSPICIOUS), Channel.platform == platform))
                if ((m.extra or {}).get("media_saved") or {}).get("send")][:limit]
    n = 0
    for mid, saved in todo:
        info, local = dict(saved), settings.path(saved["local"])
        if not local.is_file():
            info.pop("send")
            info["upload_error"] = "локальный файл удалён"
        else:
            try:
                _send(mid, info, local.read_bytes())
                n += 1
            except Exception as e:  # noqa: BLE001 — связи всё ещё нет: остальные тоже подождут
                log.warning("Файл %s снова не отправлен: %s", saved["send"]["path"], e)
                break
        with control_session() as db:
            mark(db, mid, info)
    return n


def control_session():
    from serpin_tg.db import session_scope
    return session_scope()


def summary(db: Session) -> dict:
    saved = skipped = 0
    for (ex,) in db.execute(select(Message.extra).where(Message.msg_class.in_(SUSPICIOUS))):
        if ex and "media_saved" in ex:
            if ex["media_saved"].get("skip"):
                skipped += 1
            else:
                saved += 1
    return {"saved": saved, "skipped": skipped}

