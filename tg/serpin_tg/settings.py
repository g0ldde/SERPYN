"""Настройки: сначала общий Serpyn_0.3/.env (БД, ключ AI), затем tg/.env (секреты и параметры Telegram) — он важнее.

Переменные окружения процесса важнее обоих файлов. Пути — относительно папки tg.
"""
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent  # папка tg
PROJECT = ROOT.parent  # Serpyn_0.3
DEFAULT_DB = "sqlite:///data/tg.db"


class ConfigError(RuntimeError):
    """Ошибка настройки: показывается одной строкой без трассировки."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(PROJECT / ".env", ROOT / ".env"), env_file_encoding="utf-8", extra="ignore")

    # Telegram (my.telegram.org → API development tools)
    TG_API_ID: str = ""
    TG_API_HASH: str = ""
    TG_SESSION: str = "data/telegram"  # файл сессии data/telegram.session — доступ к аккаунту, не передавать

    # Рабочая база — локальная: сбор пишет сюда быстро и без зависимости от сети
    LOCAL_DATABASE_URL: str = DEFAULT_DB
    # Сервер (общий .env): postgresql://user:pass@host:5432/db или mysql://… Пусто — без сервера
    DATABASE_URL: str = ""
    DB_SCHEMA: str = "serpin_tg"  # схема на сервере PostgreSQL: свои таблицы отдельно от чужих
    SYNC_TO_SERVER: bool = True  # отправлять на сервер после collect и раз в SYNC_EVERY с в режиме watch
    SYNC_EVERY: int = 60
    # Supabase API (общий .env): нужен только командам web-user — создать учётную запись сайта
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_KEY: str = ""
    ARCHIVE_DIR: str = "data/archive"
    RESULTS_DIR: str = "data/results"
    BATCH_DIR: str = "data/ai_batch"

    # Сбор
    HISTORY_DAYS: int = 30
    HISTORY_LIMIT: int = 5000
    COLLECT_MEMBERS: bool = True  # полный список участников групп (админы собираются всегда)
    MEMBERS_LIMIT: int = 5000
    INCLUDE_PRIVATE: bool = False  # личные чаты
    PAUSE_BETWEEN_CHATS: float = 2.0
    WRITE_BATCH: int = 200  # сообщений на одну транзакцию

    # Вступление в чаты из очереди (сайт → chat_queue). Telegram ограничивает вступления: частые — FloodWait и риск блокировки
    AUTO_JOIN: bool = True  # вступать в одобренные чаты из очереди
    AUTO_JOIN_FOUND: bool = True  # найденные в сообщениях ссылки сразу одобрять (иначе ждут решения на сайте)
    JOIN_MAX_PER_DAY: int = 20
    JOIN_PAUSE: int = 120  # секунд между вступлениями (случайно от JOIN_PAUSE до 2×JOIN_PAUSE)
    JOIN_PER_COLLECT: int = 5  # сколько вступлений за один запуск collect
    QUEUE_CHECK_EVERY: int = 30  # как часто watch проверяет очередь, секунд

    # AI: manual — очередь для Claude Code; claude — Claude API по ключу; rules — только правила, без AI
    # раннее предупреждение (alerts.py)
    ALERT_GROWTH: float = 0.3  # рост участников за 7 дней, доля
    ALERT_BURST: int = 5  # публикаций с признаками за сутки в одном чате
    # фото и видео сообщений с признаками (media.py)
    MEDIA_DOWNLOAD: bool = True
    MEDIA_MAX_MB: int = 20
    MEDIA_PER_RUN: int = 20
    MEDIA_DIR: str = "data/media"
    # снимки сайтов проектов (sites.py)
    SITES_CHECK: bool = True
    SITES_EVERY_HOURS: int = 12
    SITES_PER_RUN: int = 30
    # сведения о компаниях из интернета (osint.py): ключ и каталог Yandex Search API; без них — только сайт компании
    YANDEX_SEARCH_KEY: str = ""
    YANDEX_FOLDER_ID: str = ""
    OSINT_AUTO: bool = True  # собирать самому, когда досье становится подозрительным
    OSINT_EVERY_DAYS: int = 7  # и обновлять раз в столько дней
    # автоматика локального сайта (autopilot.py)
    AUTO_PROJECTS: bool = True  # создавать досье из связанных чатов с признаками
    AUTO_REGISTRIES: bool = True  # загружать реестры АФМ и МФЦА и сверять с ними досье
    REGISTRY_EVERY_HOURS: int = 24

    # бот уведомлений (notify.py): новые уведомления → Telegram-чат. Токен — у @BotFather, бот должен быть в чате
    NOTIFY_BOT_TOKEN: str = ""
    NOTIFY_CHAT_ID: str = ""  # id чата/канала, через запятую — несколько
    NOTIFY_MIN_SEVERITY: str = "high"  # critical — только срочные; high — срочные и важные; info — все
    NOTIFY_MAX_AGE_HOURS: int = 48  # старше — не досылать
    SITE_URL: str = "https://website03-web.vercel.app/#aiqueue"  # адрес сайта на Vercel — ссылка «Открыть на сайте» в сообщении

    AI_PROVIDER: str = "manual"
    ANTHROPIC_API_KEY: str = ""
    CLAUDE_MODEL_FAST: str = "claude-haiku-5-5"
    AI_BATCH: int = 25
    CLAUDE_CLI: str = ""  # путь к claude.exe для кнопки «Отправить на анализ»; пусто — найти самому
    AI_WA_SHARE: float = 0.25  # доля пакета AI, гарантированная WhatsApp (остальное — Telegram, он первым)

    @field_validator("LOCAL_DATABASE_URL", mode="before")
    @classmethod
    def _empty_local(cls, v):
        return (v or "").strip() or DEFAULT_DB

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _strip(cls, v):
        return (v or "").strip().strip('"').strip("'")

    def path(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else ROOT / p

    def resolve_db(self, url: str) -> str:
        """Относительный SQLite — от папки tg; postgres:// и mysql:// — с драйвером, который установлен."""
        if url.startswith(("http://", "https://")):
            raise ConfigError("DATABASE_URL — адрес сайта/API (https://…), а нужна строка подключения к базе: postgresql://… "
                              "Для Supabase: Project Settings → Database → Connection string → URI (Session pooler). "
                              "Адрес https://….supabase.co храните в SUPABASE_URL.")
        prefix = "sqlite:///"
        if url.startswith(prefix):
            p = self.path(url[len(prefix):])
            p.parent.mkdir(parents=True, exist_ok=True)
            return prefix + p.as_posix()
        for short, full in (("postgres://", "postgresql+psycopg://"), ("postgresql://", "postgresql+psycopg://"), ("mysql://", "mysql+pymysql://")):
            if url.startswith(short):
                return full + url[len(short):]
        return url

    @property
    def local_url(self) -> str:
        return self.resolve_db(self.LOCAL_DATABASE_URL)

    @property
    def server_url(self) -> str | None:
        return self.resolve_db(self.DATABASE_URL) if self.DATABASE_URL else None

    @property
    def server_schema(self) -> str | None:
        """Схема только для PostgreSQL; у SQLite и MySQL её роль играет сама база."""
        url = self.server_url or ""
        return self.DB_SCHEMA if url.startswith("postgresql") and self.DB_SCHEMA else None


def safe_url(url: str) -> str:
    """Адрес БД для вывода на экран: без пароля."""
    from sqlalchemy.engine import make_url
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<не удалось разобрать адрес БД>"


settings = Settings()
