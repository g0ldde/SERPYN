"""Таблицы досье и аналитики, которые пишет сайт (только на сервере, в локальную синхронизацию не входят).

projects / project_links — проекты и их состав (каналы, люди, реквизиты, страницы соцсетей);
dossier_edits           — ручные правки любого поля досье поверх автоматических данных;
media                   — фото, видео и файлы досье (сами файлы — в Supabase Storage, бакет serpin-media, закрытый);
graph_edges             — связи, нарисованные сотрудником на графе;
registry_checks         — проверки по реестрам АРРФР, МФЦА, stat.gov.kz, списку ЦБ РФ (ТЗ п. 2.4);
social_sources / social_posts — WhatsApp, Facebook и др. площадки, пока сборщиков для них нет — вносятся вручную;
alerts                  — раннее предупреждение (ТЗ п. 4): правила считает сборщик (alerts.py), сайт меняет статус и отметки «прочитано»;
                          поля не переименовывать — таблицу читает бот уведомлений (sent_to_bot);
site_snapshots          — снимки сайтов проектов: текст, хеш, что изменилось, возраст домена (sites.py; только чтение с сайта);
registry_entries        — выгруженные с официальных сайтов списки (лицензии АРРФР, МФЦА, предупреждения) для автосверки досье;
audit_log               — журнал аудита: кто, когда, что изменил (до/после). Пишут только триггеры, изменить нельзя (ТЗ п. 4.8).

Права: читать и добавлять/править — любой допущенный (admin, analyst); удалять — только admin.
Автор и время ставятся триггером по сессии, а не по присланным данным.
"""

EDITABLE = ("projects", "project_links", "dossier_edits", "media", "graph_edges", "registry_checks", "social_sources", "social_posts", "alerts")
READONLY = ("site_snapshots",)  # пишет только сборщик
ADMIN_WRITE = ("registry_entries",)  # загружает администратор с сайта или tg.py registry-import; в журнал — одной записью о загрузке
AI_TABLE = "ai_commands"  # кнопка «Отправить на анализ»: команду ставит admin, выполняет сборщик (analyze.py)
AUDITED = EDITABLE + ("chat_queue", "chat_settings", "reviews", "web_access")
BUCKET = "serpin-media"


def sql(schema: str) -> list[str]:
    s = f'"{schema}"'
    out = [
        f"""create table if not exists {s}.projects (
              id bigserial primary key, name text not null, description text, category text,
              status text not null default 'active' check (status in ('active', 'not_pyramid', 'archived')),
              legal_name text, bin text, domain text, city text,
              risk_level text check (risk_level in ('HIGH', 'MEDIUM', 'LOW')), risk_reason text,
              fields jsonb not null default '{{}}'::jsonb,
              created_by text, created_at timestamptz not null default now(), updated_by text, updated_at timestamptz not null default now())""",
        f"""create table if not exists {s}.project_links (
              id bigserial primary key, project_id bigint not null references {s}.projects(id) on delete cascade,
              target_type text not null check (target_type in ('channel', 'person', 'identifier', 'social')),
              target_id bigint not null, note text, created_by text, created_at timestamptz not null default now(),
              unique (project_id, target_type, target_id))""",
        f"""create table if not exists {s}.dossier_edits (
              target_type text not null check (target_type in ('channel', 'person', 'project', 'social', 'identifier')),
              target_id bigint not null, data jsonb not null default '{{}}'::jsonb,
              updated_by text, updated_at timestamptz not null default now(), primary key (target_type, target_id))""",
        f"""create table if not exists {s}.media (
              id bigserial primary key, target_type text not null, target_id bigint not null,
              kind text not null check (kind in ('image', 'video', 'file')), path text not null, name text, mime text, size bigint,
              caption text, created_by text, created_at timestamptz not null default now())""",
        f"create index if not exists media_target on {s}.media (target_type, target_id)",
        f"""create table if not exists {s}.graph_edges (
              id bigserial primary key, src_type text not null, src_id bigint not null, dst_type text not null, dst_id bigint not null,
              label text, comment text, created_by text, created_at timestamptz not null default now())""",
        f"""create table if not exists {s}.registry_checks (
              id bigserial primary key, target_type text not null, target_id bigint not null,
              registry text not null check (registry in ('AFM', 'ARRFR', 'AIFC', 'STAT_GOV', 'CBR_RF', 'OTHER')),
              subject text, status text not null check (status in ('found_licensed', 'not_found', 'warning', 'activity_mismatch', 'unknown')),
              license text, details text, source_url text, checked_by text, checked_at timestamptz not null default now())""",
        f"create index if not exists registry_target on {s}.registry_checks (target_type, target_id)",
        f"""create table if not exists {s}.social_sources (
              id bigserial primary key,
              platform text not null check (platform in ('whatsapp', 'facebook', 'telegram', 'instagram', 'tiktok', 'youtube', 'website', 'other')),
              kind text, name text not null, url text, city text, members integer, description text,
              risk_level text check (risk_level in ('HIGH', 'MEDIUM', 'LOW')),
              created_by text, created_at timestamptz not null default now(), updated_by text, updated_at timestamptz not null default now())""",
        f"""create table if not exists {s}.social_posts (
              id bigserial primary key, source_id bigint not null references {s}.social_sources(id) on delete cascade,
              author text, posted_at timestamptz, text text, url text, created_by text, created_at timestamptz not null default now())""",
        f"""create table if not exists {s}.alerts (
              id bigserial primary key, key text unique, type text not null,
              severity text not null default 'info' check (severity in ('critical', 'high', 'info')),
              title text not null, body text, target_type text, target_id bigint, evidence jsonb not null default '[]'::jsonb,
              status text not null default 'new' check (status in ('new', 'in_work', 'closed')),
              read_by jsonb not null default '[]'::jsonb, comment text, sent_to_bot boolean not null default false,
              created_by text, created_at timestamptz not null default now(), updated_by text, updated_at timestamptz not null default now())""",
        f"create index if not exists alerts_at on {s}.alerts (created_at desc)",
        f"""create table if not exists {s}.site_snapshots (
              id bigserial primary key, domain text not null, url text, captured_at timestamptz not null default now(),
              http_status integer, title text, text_hash text, text text, changed boolean not null default false, diff_summary text,
              domain_created date, registrar text, error text)""",
        f"create index if not exists site_domain on {s}.site_snapshots (domain, captured_at desc)",
        f"""create table if not exists {s}.registry_entries (
              id bigserial primary key, registry text not null check (registry in ('AFM', 'ARRFR', 'AIFC', 'STAT_GOV', 'CBR_RF', 'OTHER')),
              list_kind text not null default 'licensed' check (list_kind in ('licensed', 'warning')),
              name text not null, name_norm text, bin text, license text, activity text, domain text, url text,
              source_file text, created_by text, created_at timestamptz not null default now())""",
        f"create index if not exists registry_name on {s}.registry_entries (name_norm)",
        # реестр АФМ появился позже: у таблиц, созданных раньше, расширяем перечень
        *(f"alter table {s}.{t} drop constraint if exists {t}_registry_check, "
          f"add constraint {t}_registry_check check (registry in ('AFM', 'ARRFR', 'AIFC', 'STAT_GOV', 'CBR_RF', 'OTHER'))" for t in ("registry_checks", "registry_entries")),
        f"""create table if not exists {s}.audit_log (
              id bigserial primary key, at timestamptz not null default now(), actor text, actor_id uuid,
              action text not null, table_name text, row_id text, before jsonb, after jsonb, note text)""",
        f"create index if not exists audit_at on {s}.audit_log (at desc)",

        # автор и время — по сессии (у сборщика сессии нет: его поля не трогаем)
        f"""create or replace function {s}.web_author() returns trigger language plpgsql security definer set search_path = '' as $$
            declare who text := auth.jwt() ->> 'email';
            begin
              if auth.uid() is null then return new; end if;
              if tg_op = 'INSERT' then
                new := jsonb_populate_record(new, jsonb_build_object('created_by', who, 'created_at', now(), 'updated_by', who,
                                                                     'updated_at', now(), 'checked_by', who, 'checked_at', now()));
              else
                new := jsonb_populate_record(new, jsonb_build_object('updated_by', who, 'updated_at', now(),
                                                                     'created_by', to_jsonb(old) -> 'created_by', 'created_at', to_jsonb(old) -> 'created_at'));
              end if;
              return new;
            end $$""",
        # журнал аудита: любое изменение таблиц сайта и очереди; кто — по сессии, без сессии — сборщик
        f"""create or replace function {s}.web_audit() returns trigger language plpgsql security definer set search_path = '' as $$
            declare r jsonb := to_jsonb(coalesce(new, old));
            begin
              insert into {s}.audit_log (actor, actor_id, action, table_name, row_id, before, after)
              values (coalesce(auth.jwt() ->> 'email', 'система (сборщик или командная строка)'), auth.uid(), lower(tg_op), tg_table_name,
                      coalesce(r ->> 'id', r ->> 'channel_id', r ->> 'user_id', (r ->> 'target_type') || ':' || (r ->> 'target_id')),
                      case when tg_op <> 'INSERT' then to_jsonb(old) end, case when tg_op <> 'DELETE' then to_jsonb(new) end);
              return coalesce(new, old);
            end $$""",
        # события без изменения данных (выгрузка досье, отчёта) — сайт пишет их через эту функцию
        f"""create or replace function {s}.log_action(action text, note text, row_id text default null, table_name text default null)
            returns void language plpgsql security definer set search_path = '' as $$
            begin
              if not {s}.web_allowed() then raise exception 'нет доступа'; end if;
              insert into {s}.audit_log (actor, actor_id, action, table_name, row_id, note)
              values (auth.jwt() ->> 'email', auth.uid(), left(action, 40), left(table_name, 60), left(row_id, 60), left(note, 1000));
            end $$""",
        f"revoke all on function {s}.log_action(text, text, text, text) from public, anon",
        f"grant execute on function {s}.log_action(text, text, text, text) to authenticated",
        f"alter table {s}.audit_log enable row level security",
        f"revoke all on {s}.audit_log from anon, authenticated",
        f"grant select on {s}.audit_log to authenticated",
        f"drop policy if exists web_read on {s}.audit_log",
        f"create policy web_read on {s}.audit_log for select to authenticated using ({s}.web_allowed())",
    ]
    for t in EDITABLE:
        out += [
            f"alter table {s}.{t} enable row level security",
            f"revoke all on {s}.{t} from anon, authenticated",
            f"grant select, insert, update, delete on {s}.{t} to authenticated",
            f"drop policy if exists web_read on {s}.{t}",
            f"create policy web_read on {s}.{t} for select to authenticated using ({s}.web_allowed())",
            f"drop policy if exists web_add on {s}.{t}",
            f"create policy web_add on {s}.{t} for insert to authenticated with check ({s}.web_allowed())",
            f"drop policy if exists web_edit on {s}.{t}",
            f"create policy web_edit on {s}.{t} for update to authenticated using ({s}.web_allowed()) with check ({s}.web_allowed())",
            f"drop policy if exists web_del on {s}.{t}",
            f"create policy web_del on {s}.{t} for delete to authenticated using ({s}.web_admin())",
            f"drop trigger if exists web_author on {s}.{t}",
            f"create trigger web_author before insert or update on {s}.{t} for each row execute function {s}.web_author()",
        ]
    for t in READONLY + ADMIN_WRITE:
        out += [
            f"alter table {s}.{t} enable row level security",
            f"revoke all on {s}.{t} from anon, authenticated",
            f"grant select on {s}.{t} to authenticated",
            f"drop policy if exists web_read on {s}.{t}",
            f"create policy web_read on {s}.{t} for select to authenticated using ({s}.web_allowed())",
        ]
    for t in ADMIN_WRITE:
        out += [
            f"grant insert, delete on {s}.{t} to authenticated",
            f"drop policy if exists web_add on {s}.{t}",
            f"create policy web_add on {s}.{t} for insert to authenticated with check ({s}.web_admin())",
            f"drop policy if exists web_del on {s}.{t}",
            f"create policy web_del on {s}.{t} for delete to authenticated using ({s}.web_admin())",
            f"drop trigger if exists web_author on {s}.{t}",
            f"create trigger web_author before insert or update on {s}.{t} for each row execute function {s}.web_author()",
        ]
    t = f"{s}.{AI_TABLE}"
    out += [
        f"""create table if not exists {t} (
              id bigserial primary key, max_messages integer check (max_messages between 1 and 5000),
              status text not null default 'new' check (status in ('new', 'running', 'done', 'failed')),
              total integer, done integer, result text, created_by text, created_at timestamptz not null default now(),
              updated_at timestamptz not null default now())""",
        f"create unique index if not exists ai_commands_one on {t} ((true)) where status in ('new', 'running')",  # второй разбор одновременно не нужен
        f"""create or replace function {s}.ai_cmd_stamp() returns trigger language plpgsql security definer set search_path = '' as $$
            begin
              if auth.uid() is not null then
                new.created_by := auth.jwt() ->> 'email'; new.created_at := now(); new.updated_at := now(); new.status := 'new';
                new.total := null; new.done := null; new.result := null;
              end if;
              return new;
            end $$""",
        f"drop trigger if exists ai_cmd_stamp on {t}",
        f"create trigger ai_cmd_stamp before insert on {t} for each row execute function {s}.ai_cmd_stamp()",
        f"alter table {t} enable row level security",
        f"revoke all on {t} from anon, authenticated",
        f"grant select on {t} to authenticated",
        f"grant insert (max_messages) on {t} to authenticated",
        f"drop policy if exists web_read on {t}",
        f"create policy web_read on {t} for select to authenticated using ({s}.web_allowed())",
        f"drop policy if exists web_add on {t}",
        f"create policy web_add on {t} for insert to authenticated with check ({s}.web_admin())",
        f"drop trigger if exists web_audit on {t}",
        f"create trigger web_audit after insert on {t} for each row execute function {s}.web_audit()",
    ]
    out += [f"grant usage on all sequences in schema {s} to authenticated"]
    for t in AUDITED:
        out += [f"drop trigger if exists web_audit on {s}.{t}",
                f"create trigger web_audit after insert or update or delete on {s}.{t} for each row execute function {s}.web_audit()"]

    # ── хранилище файлов досье: закрытый бакет, доступ — только допущенным ──
    out += [
        f"""insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
            values ('{BUCKET}', '{BUCKET}', false, 524288000, array['image/*', 'video/*', 'application/pdf'])
            on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
                                           allowed_mime_types = excluded.allowed_mime_types""",
        "drop policy if exists serpin_media_read on storage.objects",
        f"create policy serpin_media_read on storage.objects for select to authenticated using (bucket_id = '{BUCKET}' and {s}.web_allowed())",
        "drop policy if exists serpin_media_add on storage.objects",
        f"create policy serpin_media_add on storage.objects for insert to authenticated with check (bucket_id = '{BUCKET}' and {s}.web_allowed())",
        "drop policy if exists serpin_media_del on storage.objects",
        f"create policy serpin_media_del on storage.objects for delete to authenticated using (bucket_id = '{BUCKET}' and {s}.web_admin())",
    ]
    return out
