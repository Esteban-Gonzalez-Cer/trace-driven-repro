-- Projects: the owner's own GitHub repositories, linked from the dashboard (C1).
--
-- What changes from the S2 schema:
--   * github_repos: the repositories the owner's GitHub App can use. Written only by the backend
--     on the owner's Mac (service role), which asks GitHub itself; never by a browser.
--   * projects: one per linked repository, with how to build and start it and where it runs.
--     Allowed users create, edit and delete them, but only the columns a person types. The
--     backend checks each new or edited project and sets its status.
--   * raw_events: crash reports exactly as an app's Sentry SDK sent them to the public receiver
--     (supabase/functions/ingest). Service role only; the backend converts and deletes them.
--   * incidents and uptime_checks belong to a project; a fingerprint is unique per project.
--   * a new command, sync_repos (refresh github_repos after installing the GitHub App).
--
-- Access stays as in S2: one allow-list (public.is_allowed()) for the owner's own tool.

-- The S2 tables must be empty: their rows have no project to belong to.
do $$
begin
  if exists (select 1 from public.incidents) or exists (select 1 from public.uptime_checks) then
    raise exception 'incidents and uptime_checks must be empty before adding projects';
  end if;
end;
$$;

create extension if not exists pgcrypto with schema extensions;

-- ---------------------------------------------------------------------------
-- github_repos: written by the backend from GitHub's own answer (never from a browser).
-- ---------------------------------------------------------------------------
create table public.github_repos (
  repo_id bigint primary key check (repo_id > 0),
  full_name text not null unique
    check (full_name ~ '^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$'),
  owner text not null check (owner ~ '^[A-Za-z0-9-]{1,39}$'),
  private boolean not null,
  default_branch text not null check (char_length(default_branch) between 1 and 255),
  installation_id bigint not null check (installation_id > 0),
  synced_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- projects
-- ---------------------------------------------------------------------------
create type public.project_status as enum ('checking', 'ready', 'error');

create table public.projects (
  id bigint generated always as identity primary key,
  name text not null check (name ~ '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$'),
  repo_id bigint not null unique references public.github_repos (repo_id) on delete restrict,
  branch text not null
    check (branch ~ '^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$' and branch !~ '\.\.|//|/$|\.lock$'),
  python_version text not null default '3.12'
    check (python_version in ('3.10', '3.11', '3.12', '3.13')),
  lock_file text not null default 'requirements.lock'
    check (lock_file ~ '^[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}$' and lock_file !~ '\.\.|//|/$'),
  server_kind text not null default 'asgi' check (server_kind in ('asgi', 'wsgi')),
  -- module:attribute, e.g. app.main:app; started as an argument list, never through a shell.
  app_module text not null
    check (app_module ~ '^[A-Za-z_][A-Za-z0-9_]{0,59}(\.[A-Za-z_][A-Za-z0-9_]{0,59}){0,5}:[A-Za-z_][A-Za-z0-9_]{0,59}$'),
  health_path text not null default '/health'
    check (health_path ~ '^/[A-Za-z0-9._~/-]{0,199}$' and health_path !~ '\.\.|//'),
  -- The deployed server: https and a public host name only (no port, path, user or IP literal).
  public_url text not null
    check (public_url ~ '^https://([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'
           and char_length(public_url) <= 260),
  status public.project_status not null default 'checking',
  status_message text not null default '' check (char_length(status_message) <= 1000),
  -- The key in the project's DSN. Made here; nobody can choose it (rotate_dsn_key changes it).
  dsn_key text not null unique default encode(extensions.gen_random_bytes(24), 'hex')
    check (dsn_key ~ '^[0-9a-f]{48}$'),
  created_by uuid default auth.uid() references auth.users (id) on delete set null,
  checked_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create trigger projects_updated_at
  before update on public.projects
  for each row execute function public.set_updated_at();

-- A new project, or a change to how it is built, started or reached, is checked again by the
-- backend before anything uses it.
create function public.recheck_project()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'INSERT' or (new.branch, new.python_version, new.lock_file, new.server_kind,
                          new.app_module, new.health_path, new.public_url)
                       is distinct from
                         (old.branch, old.python_version, old.lock_file, old.server_kind,
                          old.app_module, old.health_path, old.public_url) then
    new.status := 'checking';
    new.status_message := '';
    new.checked_at := null;
  end if;
  return new;
end;
$$;
create trigger projects_recheck
  before insert or update on public.projects
  for each row execute function public.recheck_project();

-- At most 20 projects: each one is health-checked every 10 seconds.
create function public.limit_projects()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if (select count(*) from public.projects) >= 20 then
    raise exception 'at most 20 projects' using errcode = 'P0001';
  end if;
  return new;
end;
$$;
create trigger projects_limit
  before insert on public.projects
  for each row execute function public.limit_projects();

-- ---------------------------------------------------------------------------
-- raw_events: what the public receiver accepted, waiting for the backend. Never readable by
-- an API role other than the service role (the events can hold the app's request data).
-- ---------------------------------------------------------------------------
create table public.raw_events (
  id bigint generated always as identity primary key,
  project_id bigint not null references public.projects (id) on delete cascade,
  received_at timestamptz not null default now(),
  event jsonb not null
    check (jsonb_typeof(event) = 'object' and octet_length(event::text) <= 1048576)
);
create index raw_events_project_received_idx on public.raw_events (project_id, received_at);

-- Per project, per minute: how many events the receiver accepted (rate limit).
create table public.ingest_minutes (
  project_id bigint not null references public.projects (id) on delete cascade,
  minute timestamptz not null,
  events integer not null default 0 check (events >= 0),
  primary key (project_id, minute)
);

-- The receiver's only write: count the event against the project's limits, then store it.
-- Returns 'ok', 'rate_limited' (over 60 a minute) or 'backlog_full' (500 waiting). The DSN key
-- is checked by the receiver before calling this, in constant time.
create function public.accept_raw_event(p_project bigint, p_event jsonb)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  counted integer;
begin
  if (select count(*) from public.raw_events where project_id = p_project) >= 500 then
    return 'backlog_full';
  end if;
  insert into public.ingest_minutes as m (project_id, minute, events)
    values (p_project, date_trunc('minute', now()), 1)
    on conflict (project_id, minute) do update set events = m.events + 1
    returning events into counted;
  if counted > 60 then
    return 'rate_limited';
  end if;
  insert into public.raw_events (project_id, event) values (p_project, p_event);
  return 'ok';
end;
$$;

-- A new DSN key for a project (the old one stops working at once).
create function public.rotate_dsn_key(p_project bigint)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not public.is_allowed() then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  update public.projects
     set dsn_key = encode(extensions.gen_random_bytes(24), 'hex')
   where id = p_project;
  if not found then
    raise exception 'no such project' using errcode = 'P0002';
  end if;
end;
$$;

-- ---------------------------------------------------------------------------
-- incidents and uptime checks belong to a project.
-- ---------------------------------------------------------------------------
alter table public.incidents
  add column project_id bigint not null references public.projects (id) on delete cascade;
alter table public.incidents drop constraint incidents_fingerprint_key;
alter table public.incidents
  add constraint incidents_project_fingerprint_key unique (project_id, fingerprint);
create index incidents_project_last_seen_idx on public.incidents (project_id, last_seen desc);

alter table public.uptime_checks
  add column project_id bigint not null references public.projects (id) on delete cascade;
create index uptime_checks_project_checked_idx on public.uptime_checks (project_id, checked_at desc);

-- ---------------------------------------------------------------------------
-- commands: one more name.
-- ---------------------------------------------------------------------------
alter table public.commands drop constraint commands_name_known;
alter table public.commands add constraint commands_name_known
  check (name in ('traffic_start', 'traffic_stop', 'retry_fix', 'sync_repos'));

drop policy "allowed users insert known commands as themselves" on public.commands;
create policy "allowed users insert known commands as themselves"
  on public.commands for insert to authenticated
  with check (
    (select public.is_allowed())
    and requested_by = (select auth.uid())
    and name in ('traffic_start', 'traffic_stop', 'retry_fix', 'sync_repos')
    and handled_at is null
    and result is null
  );

-- ---------------------------------------------------------------------------
-- Function rights.
-- ---------------------------------------------------------------------------
revoke all on function public.recheck_project() from public, anon, authenticated;
revoke all on function public.limit_projects() from public, anon, authenticated;
revoke all on function public.accept_raw_event(bigint, jsonb) from public, anon, authenticated;
grant execute on function public.accept_raw_event(bigint, jsonb) to service_role;
revoke all on function public.rotate_dsn_key(bigint) from public, anon;
grant execute on function public.rotate_dsn_key(bigint) to authenticated, service_role;

-- ---------------------------------------------------------------------------
-- Table rights (explicit; start from nothing).
-- ---------------------------------------------------------------------------
revoke all on public.github_repos, public.projects, public.raw_events, public.ingest_minutes
  from public, anon, authenticated;
grant select, insert, update, delete on
  public.github_repos, public.projects, public.raw_events, public.ingest_minutes
  to service_role;
grant usage, select on all sequences in schema public to service_role;

grant select on public.github_repos, public.projects to authenticated;
-- Column-level: a person types these; status, dsn_key, created_by and the times are not theirs.
grant insert (name, repo_id, branch, python_version, lock_file, server_kind, app_module,
              health_path, public_url)
  on public.projects to authenticated;
grant update (name, branch, python_version, lock_file, server_kind, app_module, health_path,
              public_url)
  on public.projects to authenticated;
grant delete on public.projects to authenticated;

-- ---------------------------------------------------------------------------
-- Row-level security.
-- ---------------------------------------------------------------------------
alter table public.github_repos enable row level security;
alter table public.github_repos force row level security;
alter table public.projects enable row level security;
alter table public.projects force row level security;
alter table public.raw_events enable row level security;
alter table public.raw_events force row level security;
alter table public.ingest_minutes enable row level security;
alter table public.ingest_minutes force row level security;

-- raw_events, ingest_minutes: no policies, so only the service role reaches them.

create policy "allowed users read repos"
  on public.github_repos for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users read projects"
  on public.projects for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users create projects as themselves"
  on public.projects for insert to authenticated
  with check ((select public.is_allowed()) and created_by = (select auth.uid()));

create policy "allowed users edit projects"
  on public.projects for update to authenticated
  using ((select public.is_allowed()))
  with check ((select public.is_allowed()));

create policy "allowed users delete projects"
  on public.projects for delete to authenticated
  using ((select public.is_allowed()));

-- ---------------------------------------------------------------------------
-- Realtime: project status changes too (Checking -> Ready).
-- ---------------------------------------------------------------------------
alter publication supabase_realtime add table public.projects;
