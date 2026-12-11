"""Доступ сайта к данным напрямую через Supabase (без своего сервера).

Сайт — статические HTML/JS — читает таблицы схемы serpin_tg через REST API Supabase с публичным ключом (anon).
Публичный ключ виден всем, поэтому защищает не он, а правила БД:
- анонимным запросам схема недоступна совсем;
- войти можно только учётной записью Supabase Auth, и читать — только тем, кто внесён в serpin_tg.web_access
  (иначе любой, кто зарегистрируется в проекте, увидел бы данные);
- только чтение: изменять данные через API нельзя никому, кроме сборщика (он пишет напрямую в БД).
"""
import json
import secrets
import urllib.error
import urllib.request

from sqlalchemy import text

from serpin_tg.settings import ConfigError, settings


ROLES = ("admin", "analyst")  # admin — управляет очередью и приоритетами; analyst — смотрит, предлагает чаты, оценивает

# Таблицы управления живут только на сервере (их пишет сайт), сборщик читает их напрямую — в локальную синхронизацию не входят.
CONTROL_TABLES = ("chat_queue", "chat_settings", "reviews", "worker_state")  # wa_chats — в whatsapp/serpin_wa/server.py


def _sql(schema: str, tables: list[str]) -> list[str]:
    s = f'"{schema}"'
    out = [
        f"create table if not exists {s}.web_access (user_id uuid primary key, email text, added_at timestamptz default now())",
        f"alter table {s}.web_access add column if not exists role text not null default 'analyst'",
        f"alter table {s}.web_access drop constraint if exists web_access_role_check",
        f"alter table {s}.web_access add constraint web_access_role_check check (role in ('admin', 'analyst'))",
        f"alter table {s}.web_access enable row level security",
        f"drop policy if exists web_self on {s}.web_access",
        f"create policy web_self on {s}.web_access for select to authenticated using (user_id = auth.uid())",
        f"""create or replace function {s}.web_allowed() returns boolean language sql stable security definer set search_path = ''
            as $$ select exists(select 1 from {s}.web_access where user_id = auth.uid()) $$""",
        f"""create or replace function {s}.web_admin() returns boolean language sql stable security definer set search_path = ''
            as $$ select exists(select 1 from {s}.web_access where user_id = auth.uid() and role = 'admin') $$""",
        f"revoke all on function {s}.web_allowed() from public, anon",
        f"revoke all on function {s}.web_admin() from public, anon",
        f"grant execute on function {s}.web_allowed() to authenticated",
        f"grant execute on function {s}.web_admin() to authenticated",
        f"revoke all on schema {s} from anon",
        f"grant usage on schema {s} to authenticated",
        f"grant select on {s}.web_access to authenticated",

        # ── очередь чатов: добавлены с сайта (manual) или найдены сборщиком в сообщениях (found) ──
        f"""create table if not exists {s}.chat_queue (
              id bigserial primary key,
              target text not null unique,              -- @username или +хеш приглашения
              link text,                                 -- как ввели или нашли
              source text not null default 'manual' check (source in ('manual', 'found')),
              reason text,
              found_in_channel_id integer,
              priority smallint not null default 2 check (priority between 1 and 3),   -- 1 высокий, 2 обычный, 3 низкий
              status text not null default 'new'
                check (status in ('new', 'approved', 'joining', 'joined', 'requested', 'failed', 'rejected')),
              error text, attempts integer not null default 0,
              channel_tg_id bigint, title text,
              requested_by text, decided_by text,
              created_at timestamptz not null default now(), updated_at timestamptz not null default now(), done_at timestamptz)""",
        # ── настройки сбора по чатам: приоритет и пауза ──
        f"""create table if not exists {s}.chat_settings (
              channel_id integer primary key,
              priority smallint not null default 2 check (priority between 1 and 3),
              enabled boolean not null default true,
              note text, updated_by text, updated_at timestamptz not null default now())""",
        # ── оценки сотрудников: вывод AI по сообщению, качество сбора по источнику, профиль участника ──
        f"""create table if not exists {s}.reviews (
              id bigserial primary key,
              target_type text not null check (target_type in ('message', 'channel', 'person')),
              target_id integer not null,
              aspect text not null default 'ai' check (aspect in ('ai', 'parse', 'profile')),
              verdict text check (verdict in ('confirm', 'refute', 'unsure')),
              stars smallint check (stars between 1 and 5),
              comment text,
              reviewer text, reviewer_id uuid,
              created_at timestamptz not null default now())""",
        f"create index if not exists reviews_target on {s}.reviews (target_type, target_id)",
        # ── состояние сборщика: когда последний раз был на связи, что делает ──
        f"create table if not exists {s}.worker_state (key text primary key, value jsonb, updated_at timestamptz not null default now())",

        # ── вход по QR с сайта (Telegram): сборщик кладёт текущий QR, видит только admin ──
        f"""create table if not exists {s}.login_qr (key text primary key, qr text, expires_at timestamptz,
              updated_at timestamptz not null default now())""",

        # автор записи берётся из сессии, а не из присланных данных
        f"""create or replace function {s}.web_stamp() returns trigger language plpgsql security definer set search_path = '' as $$
            begin
              if auth.uid() is null then return new; end if;   -- сборщик пишет напрямую, его поля не трогаем
              if tg_table_name = 'reviews' then
                new.reviewer := auth.jwt() ->> 'email'; new.reviewer_id := auth.uid(); new.created_at := now();
              elsif tg_table_name = 'chat_queue' then
                if tg_op = 'INSERT' then
                  new.requested_by := auth.jwt() ->> 'email'; new.source := 'manual'; new.attempts := 0; new.error := null;
                  new.channel_tg_id := null; new.title := null; new.done_at := null; new.created_at := now();
                  if new.status not in ('new', 'approved') then new.status := 'new'; end if;
                else
                  new.decided_by := auth.jwt() ->> 'email';
                end if;
                if new.status = 'approved' and not {s}.web_admin() then new.status := 'new'; end if;
                new.updated_at := now();
              elsif tg_table_name = 'chat_settings' then
                new.updated_by := auth.jwt() ->> 'email'; new.updated_at := now();
              end if;
              return new;
            end $$""",
    ]
    for t in ("reviews", "chat_queue", "chat_settings"):
        out += [f"drop trigger if exists web_stamp on {s}.{t}",
                f"create trigger web_stamp before insert or update on {s}.{t} for each row execute function {s}.web_stamp()"]
    out += [
        f"alter table {s}.{t} enable row level security" for t in CONTROL_TABLES
    ] + [
        f"revoke all on {s}.{t} from anon, authenticated" for t in CONTROL_TABLES
    ] + [
        f"grant select on {s}.{t} to authenticated" for t in CONTROL_TABLES
    ] + [
        f"grant insert (target, link, reason, priority, status) on {s}.chat_queue to authenticated",
        f"grant update (priority, status) on {s}.chat_queue to authenticated",
        f"grant usage on sequence {s}.chat_queue_id_seq to authenticated",
        f"grant insert (channel_id, priority, enabled, note) on {s}.chat_settings to authenticated",
        f"grant update (channel_id, priority, enabled, note) on {s}.chat_settings to authenticated",  # channel_id — для upsert сайта
        f"grant insert (target_type, target_id, aspect, verdict, stars, comment) on {s}.reviews to authenticated",
        f"grant usage on sequence {s}.reviews_id_seq to authenticated",
    ]
    for t in CONTROL_TABLES:
        out += [f"drop policy if exists web_read on {s}.{t}",
                f"create policy web_read on {s}.{t} for select to authenticated using ({s}.web_allowed())"]
    out += [
        # предложить чат может любой допущенный, вступление одобряет только admin (см. web_stamp)
        f"drop policy if exists web_add on {s}.chat_queue",
        f"create policy web_add on {s}.chat_queue for insert to authenticated with check ({s}.web_allowed())",
        f"drop policy if exists web_decide on {s}.chat_queue",
        f"create policy web_decide on {s}.chat_queue for update to authenticated using ({s}.web_admin()) with check ({s}.web_admin())",
        f"drop policy if exists web_set on {s}.chat_settings",
        f"create policy web_set on {s}.chat_settings for insert to authenticated with check ({s}.web_admin())",
        f"drop policy if exists web_set_upd on {s}.chat_settings",
        f"create policy web_set_upd on {s}.chat_settings for update to authenticated using ({s}.web_admin()) with check ({s}.web_admin())",
        f"drop policy if exists web_review on {s}.reviews",
        f"create policy web_review on {s}.reviews for insert to authenticated with check ({s}.web_allowed())",
    ]
    out += [f"alter table {s}.login_qr enable row level security", f"revoke all on {s}.login_qr from anon, authenticated",
            f"grant select on {s}.login_qr to authenticated", f"drop policy if exists web_read on {s}.login_qr",
            f"create policy web_read on {s}.login_qr for select to authenticated using ({s}.web_admin())"]
    for t in tables:
        q = f'{s}."{t}"'
        out += [f"alter table {q} enable row level security",
                f"revoke all on {q} from anon, authenticated",
                f"grant select on {q} to authenticated",
                f"drop policy if exists web_read on {q}",
                f"create policy web_read on {q} for select to authenticated using ({s}.web_allowed())"]
    return out


def apply(eng=None) -> list[str]:
    """Правила доступа для всех таблиц сборщика. Повторный запуск безопасен."""
    from serpin_tg.dbsync import server_engine, tables
    eng = eng or server_engine()
    schema = settings.server_schema
    if eng.dialect.name != "postgresql" or not schema:
        raise ConfigError("Доступ сайта настраивается только для PostgreSQL (Supabase) со схемой DB_SCHEMA")
    names = [t.name for t in tables()]
    with eng.begin() as conn:
        from serpin_tg import websql
        for q in _sql(schema, names) + websql.sql(schema):
            conn.execute(text(q))
        expose(conn, schema)
        conn.execute(text("notify pgrst, 'reload schema'"))  # API сразу видит новые таблицы
    return names


def expose(conn, schema: str) -> bool:
    """Открыть схему для REST API Supabase (то же, что Project Settings → Data API → Exposed schemas).
    Уже открытые схемы сохраняются; если список ещё не задавался в БД — у Supabase по умолчанию это public, graphql_public."""
    cfg = conn.execute(text("select rolconfig from pg_roles where rolname = 'authenticator'")).scalar() or []
    current = next((x.split("=", 1)[1] for x in cfg if x.startswith("pgrst.db_schemas=")), "public, graphql_public")
    names = [s.strip() for s in current.split(",") if s.strip()]
    if schema in names:
        return False
    value = ", ".join(names + [schema]).replace("'", "")
    conn.execute(text(f"alter role authenticator set pgrst.db_schemas = '{value}'"))
    conn.execute(text("notify pgrst, 'reload config'"))
    conn.execute(text("notify pgrst, 'reload schema'"))
    return True


def _admin(method: str, path: str, body: dict | None = None) -> dict:
    if not (settings.SUPABASE_URL and settings.SUPABASE_SERVICE_KEY):
        raise ConfigError("Нужны SUPABASE_URL и SUPABASE_SERVICE_KEY в общем .env")
    req = urllib.request.Request(settings.SUPABASE_URL.rstrip("/") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"apikey": settings.SUPABASE_SERVICE_KEY, "Authorization": f"Bearer {settings.SUPABASE_SERVICE_KEY}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")[:300]
        raise ConfigError(f"Supabase Auth ответил {e.code}: {msg}") from None


def add_user(email: str, role: str = "analyst") -> tuple[str, str | None]:
    """Создаёт учётную запись сайта (если её нет) и открывает ей доступ с ролью. Возвращает (id, временный пароль или None)."""
    from serpin_tg.dbsync import server_engine
    if role not in ROLES:
        raise ConfigError(f"Роль: {', '.join(ROLES)}")
    email = email.strip().lower()
    eng = server_engine()
    with eng.connect() as conn:
        uid = conn.execute(text("select id from auth.users where lower(email) = :e"), {"e": email}).scalar()
    password = None
    if uid is None:
        password = secrets.token_urlsafe(12)
        uid = _admin("POST", "/auth/v1/admin/users", {"email": email, "password": password, "email_confirm": True})["id"]
    with eng.begin() as conn:
        conn.execute(text(f'insert into "{settings.server_schema}".web_access (user_id, email, role) values (:u, :e, :r) '
                          "on conflict (user_id) do update set email = excluded.email, role = excluded.role"), {"u": str(uid), "e": email, "r": role})
    return str(uid), password


def remove_user(email: str) -> int:
    from serpin_tg.dbsync import server_engine
    with server_engine().begin() as conn:
        return conn.execute(text(f'delete from "{settings.server_schema}".web_access where lower(email) = :e'),
                            {"e": email.strip().lower()}).rowcount


def list_users() -> list[tuple]:
    from serpin_tg.dbsync import server_engine
    with server_engine().connect() as conn:
        return [tuple(r) for r in conn.execute(text(f'select email, role, added_at from "{settings.server_schema}".web_access order by added_at'))]
