"""Базы данных.

Рабочая база — локальная (LOCAL_DATABASE_URL, SQLite): сбор пишет в неё быстро и без зависимости от сети.
Сервер (DATABASE_URL из общего .env, например Supabase PostgreSQL) получает данные синхронизацией (dbsync.py)
в отдельную схему DB_SCHEMA — чужие таблицы сервера не затрагиваются.
"""
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import DateTime, create_engine, event, inspect, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from serpin_tg.settings import settings


def _now() -> datetime:
    return datetime.utcnow()


class Base(DeclarativeBase):
    # Время последнего изменения строки в любой таблице: синхронизация отправляет только изменённое
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, index=True)


def make_engine(url: str, schema: str | None = None):
    sqlite = url.startswith("sqlite")
    if sqlite:
        args = {"check_same_thread": False, "timeout": 30}
    elif url.startswith("postgresql+psycopg"):
        args = {"prepare_threshold": None, "connect_timeout": 15}  # пулер Supabase (порт 6543) не держит prepared statements
    else:
        args = {}
    eng = create_engine(url, connect_args=args, pool_pre_ping=not sqlite)
    if sqlite:
        @event.listens_for(eng, "connect")
        def _pragma(conn, _):  # сборщик и отчёты могут работать одновременно
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()
    elif schema:
        eng = eng.execution_options(schema_translate_map={None: schema})
    return eng


engine = make_engine(settings.local_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def add_missing_columns(eng=None, schema: str | None = None) -> list[str]:
    """Новые nullable-поля и индексы в существующих таблицах без потери данных."""
    eng = eng or engine
    insp = inspect(eng)
    tables = set(insp.get_table_names(schema=schema))
    prefix = f'"{schema}".' if schema else ""
    added = []
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                continue
            have = {c["name"] for c in insp.get_columns(table.name, schema=schema)}
            for col in table.columns:
                if col.name not in have and col.nullable and not col.primary_key:
                    conn.exec_driver_sql(f'ALTER TABLE {prefix}"{table.name}" ADD COLUMN "{col.name}" {col.type.compile(eng.dialect)}')
                    added.append(f"{table.name}.{col.name}")
    if added:  # индексы новых колонок в уже существующих таблицах (новые таблицы создаст create_all вместе с индексами)
        for table in Base.metadata.sorted_tables:
            if table.name in tables:
                for idx in table.indexes:
                    idx.create(eng, checkfirst=True)
    return added


def init_db() -> None:
    from serpin_tg import models  # noqa: F401  регистрирует таблицы
    from serpin_tg.keywords import DEFAULT_KEYWORDS

    add_missing_columns()
    Base.metadata.create_all(engine)
    from serpin_tg.dbsync import stamp_missing
    stamp_missing()
    with session_scope() as db:
        if db.scalar(select(models.Keyword.id).limit(1)) is None:
            db.add_all(models.Keyword(term=t, lang=lang, sign_code=code, weight=w) for t, lang, code, w in DEFAULT_KEYWORDS)
