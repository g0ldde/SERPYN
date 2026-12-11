"""Настройки WhatsApp: общий Serpyn_0.3/.env, затем whatsapp/.env (он важнее). Пути — относительно папки whatsapp.

База, сервер, фильтр, AI, медиа и уведомления — общие с Telegram (tg/serpin_tg/settings.py, tg/.env): данные WhatsApp
ложатся в ту же локальную базу tg/data/tg.db и уходят на тот же сервер.
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent  # папка whatsapp
PROJECT = ROOT.parent  # Serpyn_0.3


class WaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(PROJECT / ".env", ROOT / ".env"), env_file_encoding="utf-8", extra="ignore")

    WA_SESSION: str = "data/whatsapp.sqlite3"  # сессия WhatsApp — доступ к аккаунту, не передавать
    WA_MAX_CHATS: int = 3
    WA_HISTORY_DAYS: int = 90  # насколько глубоко дозагружать историю выбранных групп
    WA_HISTORY_PAGE: int = 50  # сообщений за один запрос к телефону
    WA_HISTORY_PAUSE: float = 3.0  # секунд между запросами истории (случайно до 2×)
    WA_BUFFER_MINUTES: int = 30  # сколько держать в памяти историю невыбранных групп после входа (на диск не пишется)
    WA_BUFFER_PER_CHAT: int = 5000
    WA_GROUP_REFRESH_HOURS: int = 6  # участники, роли и снимок роста выбранных групп
    WA_ONCE_MAX_MINUTES: int = 30  # login --once: не дольше

    def path(self, value: str) -> Path:
        p = Path(value)
        p = p if p.is_absolute() else ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


ws = WaSettings()
