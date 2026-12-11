"""Таблица выбора групп WhatsApp на сервере (Supabase): serpin_tg.wa_chats.

Сборщик присылает список групп аккаунта (названия и число участников), на сайте admin отмечает до 3 для сбора.
Не больше 3 проверяет сама БД (триггер wa_pick), в журнал аудита попадает только изменение выбора.
Нужны функции доступа сайта из tg (web_allowed, web_admin, web_audit): сначала `py -3.11 tg.py web-setup`, затем `py -3.11 wa.py setup`.
"""
from sqlalchemy import text

from serpin_tg.settings import ConfigError, settings


def sql(schema: str) -> list[str]:
    s = f'"{schema}"'
    return [
        f"""create table if not exists {s}.wa_chats (
              jid text primary key, title text, kind text, participants integer, description text,
              selected boolean not null default false, selected_by text, selected_at timestamptz,
              channel_id integer, status text, messages integer, history_until timestamptz, last_msg_at timestamptz, error text,
              seen_at timestamptz, left_at timestamptz, collected_at timestamptz, updated_at timestamptz not null default now())""",
        f"""create or replace function {s}.wa_pick() returns trigger language plpgsql security definer set search_path = '' as $$
            begin
              if new.selected and not coalesce(old.selected, false) then
                if (select count(*) from {s}.wa_chats where selected and jid <> new.jid) >= 3 then
                  raise exception 'Можно выбрать не больше 3 чатов WhatsApp: сначала снимите выбор с другого';
                end if;
                new.selected_at := now();
                if auth.uid() is not null then new.selected_by := auth.jwt() ->> 'email'; end if;
              elsif not new.selected and coalesce(old.selected, false) and auth.uid() is not null then
                new.selected_by := auth.jwt() ->> 'email';
              end if;
              new.updated_at := now();
              return new;
            end $$""",
        f"drop trigger if exists wa_pick on {s}.wa_chats",
        f"create trigger wa_pick before insert or update on {s}.wa_chats for each row execute function {s}.wa_pick()",
        f"alter table {s}.wa_chats enable row level security",
        f"revoke all on {s}.wa_chats from anon, authenticated",
        f"grant select on {s}.wa_chats to authenticated",
        f"grant update (selected) on {s}.wa_chats to authenticated",
        f"drop policy if exists web_read on {s}.wa_chats",
        f"create policy web_read on {s}.wa_chats for select to authenticated using ({s}.web_allowed())",
        f"drop policy if exists web_pick on {s}.wa_chats",
        f"create policy web_pick on {s}.wa_chats for update to authenticated using ({s}.web_admin()) with check ({s}.web_admin())",
        f"drop trigger if exists web_audit on {s}.wa_chats",
        f"create trigger web_audit after update of selected on {s}.wa_chats for each row "
        f"when (old.selected is distinct from new.selected) execute function {s}.web_audit()",

        # ── вход по QR с сайта: сборщик кладёт сюда текущий QR (картинка SVG), видит только admin ──
        f"""create table if not exists {s}.wa_login (key text primary key, qr text, expires_at timestamptz,
              updated_at timestamptz not null default now())""",
        f"alter table {s}.wa_login enable row level security",
        f"revoke all on {s}.wa_login from anon, authenticated",
        f"grant select on {s}.wa_login to authenticated",
        f"drop policy if exists web_read on {s}.wa_login",
        f"create policy web_read on {s}.wa_login for select to authenticated using ({s}.web_admin())",

        # ── команды с сайта (admin): обновить список групп, загрузить историю заново, переподключиться, выйти ──
        f"""create table if not exists {s}.wa_commands (
              id bigserial primary key,
              command text not null check (command in ('refresh_groups', 'reload_history', 'reconnect', 'logout')),
              arg text, status text not null default 'new' check (status in ('new', 'running', 'done', 'failed')),
              result text, created_by text, created_at timestamptz not null default now(), started_at timestamptz, done_at timestamptz)""",
        f"""create or replace function {s}.wa_cmd_stamp() returns trigger language plpgsql security definer set search_path = '' as $$
            begin
              if auth.uid() is not null then
                new.created_by := auth.jwt() ->> 'email'; new.created_at := now(); new.status := 'new';
                new.result := null; new.started_at := null; new.done_at := null;
              end if;
              return new;
            end $$""",
        f"drop trigger if exists wa_cmd_stamp on {s}.wa_commands",
        f"create trigger wa_cmd_stamp before insert on {s}.wa_commands for each row execute function {s}.wa_cmd_stamp()",
        f"alter table {s}.wa_commands enable row level security",
        f"revoke all on {s}.wa_commands from anon, authenticated",
        f"grant select on {s}.wa_commands to authenticated",
        f"grant insert (command, arg) on {s}.wa_commands to authenticated",
        f"grant usage on sequence {s}.wa_commands_id_seq to authenticated",
        f"drop policy if exists web_read on {s}.wa_commands",
        f"create policy web_read on {s}.wa_commands for select to authenticated using ({s}.web_allowed())",
        f"drop policy if exists web_add on {s}.wa_commands",
        f"create policy web_add on {s}.wa_commands for insert to authenticated with check ({s}.web_admin())",
        # ── ссылки-приглашения WhatsApp, найденные в сообщениях (Telegram и WhatsApp): какая это группа — без вступления ──
        f"""create table if not exists {s}.wa_links (code text primary key, jid text, title text, participants integer, description text,
              error text, resolved_at timestamptz not null default now())""",
        f"alter table {s}.wa_links enable row level security",
        f"revoke all on {s}.wa_links from anon, authenticated",
        f"grant select on {s}.wa_links to authenticated",
        f"drop policy if exists web_read on {s}.wa_links",
        f"create policy web_read on {s}.wa_links for select to authenticated using ({s}.web_allowed())",
        f"drop trigger if exists web_audit on {s}.wa_commands",
        f"create trigger web_audit after insert on {s}.wa_commands for each row execute function {s}.web_audit()",
    ]


def apply() -> None:
    from serpin_tg.dbsync import server_engine
    eng, schema = server_engine(), settings.server_schema
    if eng.dialect.name != "postgresql" or not schema:
        raise ConfigError("Таблица выбора чатов создаётся только на PostgreSQL (Supabase) со схемой DB_SCHEMA")
    with eng.begin() as conn:
        if not conn.execute(text("select to_regprocedure(:f)"), {"f": f'"{schema}".web_admin()'}).scalar():
            raise ConfigError("Сначала настройте доступ сайта: py -3.11 tg\\tg.py web-setup")
        for q in sql(schema):
            conn.execute(text(q))
        conn.execute(text("notify pgrst, 'reload schema'"))
