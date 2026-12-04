-- Live demo schema (issue #95, S2).
--
-- Who can do what (enforced below, tested in supabase/tests/):
--   * service_role (the backend on the owner's Mac, secret key): reads and writes everything;
--     it bypasses row-level security.
--   * authenticated users for whom public.is_allowed() is true (email on public.allowed_emails
--     AND confirmed): SELECT on the data tables; INSERT into public.commands, only the fixed
--     command names, only as themselves. No UPDATE or DELETE anywhere.
--   * any other signed-in user: sees no rows, cannot insert.
--   * anon (not signed in): no table rights at all.
--
-- Row-level security is enabled AND forced on every table, and table rights are granted
-- explicitly instead of relying on the platform's default grants.

-- ---------------------------------------------------------------------------
-- Secure defaults for tables created later in this schema by the migration role:
-- no automatic rights for anon or authenticated.
-- ---------------------------------------------------------------------------
alter default privileges in schema public revoke all on tables from anon, authenticated;
alter default privileges in schema public revoke all on sequences from anon, authenticated;

-- ---------------------------------------------------------------------------
-- Types
-- ---------------------------------------------------------------------------
create type public.incident_status as enum ('new', 'fixing', 'fixed_preview', 'pr_opened', 'not_fixed');

-- ---------------------------------------------------------------------------
-- Shared trigger: keep updated_at current.
-- ---------------------------------------------------------------------------
create function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

-- ---------------------------------------------------------------------------
-- allowed_emails: the dashboard allow-list. Written only by the owner (SQL editor) or the
-- service role. Nobody else can read it.
-- ---------------------------------------------------------------------------
create table public.allowed_emails (
  email text primary key,
  note text check (note is null or char_length(note) <= 200),
  created_at timestamptz not null default now(),
  constraint allowed_emails_lowercase check (email = lower(btrim(email))),
  constraint allowed_emails_shape check (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' and char_length(email) <= 320)
);
comment on table public.allowed_emails is
  'Dashboard allow-list. Emails are stored lowercased (a trigger normalizes them).';

create function public.normalize_allowed_email()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.email := lower(btrim(new.email));
  return new;
end;
$$;

create trigger allowed_emails_normalize
  before insert or update on public.allowed_emails
  for each row execute function public.normalize_allowed_email();

-- ---------------------------------------------------------------------------
-- incidents: one row per distinct crash (grouped by fingerprint).
-- ---------------------------------------------------------------------------
create table public.incidents (
  id bigint generated always as identity primary key,
  fingerprint text not null unique check (char_length(fingerprint) between 1 and 200),
  exception_type text not null check (char_length(exception_type) between 1 and 200),
  message text not null default '' check (char_length(message) <= 4000),
  file text check (file is null or char_length(file) <= 500),
  function text check (function is null or char_length(function) <= 200),
  status public.incident_status not null default 'new',
  event_count integer not null default 1 check (event_count >= 0),
  first_seen timestamptz not null default now(),
  last_seen timestamptz not null default now(),
  release_sha text check (release_sha is null or release_sha ~ '^[0-9a-f]{7,40}$'),
  -- Only https links, so the dashboard can never be handed a javascript: URL.
  pr_url text check (pr_url is null or (pr_url ~ '^https://github\.com/[^\s]+$' and char_length(pr_url) <= 300)),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint incidents_seen_order check (last_seen >= first_seen)
);
create index incidents_last_seen_idx on public.incidents (last_seen desc);
create index incidents_status_idx on public.incidents (status);
create trigger incidents_updated_at
  before update on public.incidents
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- incident_events: the timeline shown on an incident's page.
-- ---------------------------------------------------------------------------
create table public.incident_events (
  id bigint generated always as identity primary key,
  incident_id bigint not null references public.incidents (id) on delete cascade,
  step text not null check (step ~ '^[a-z][a-z0-9_]{0,39}$'),
  state text not null check (state in ('started', 'succeeded', 'failed', 'skipped', 'info')),
  message text not null default '' check (char_length(message) <= 2000),
  details jsonb not null default '{}'::jsonb
    check (jsonb_typeof(details) = 'object' and octet_length(details::text) <= 65536),
  created_at timestamptz not null default now()
);
create index incident_events_incident_created_idx on public.incident_events (incident_id, created_at);

-- ---------------------------------------------------------------------------
-- fix_jobs: one AI fix attempt for an incident.
-- ---------------------------------------------------------------------------
create table public.fix_jobs (
  id bigint generated always as identity primary key,
  incident_id bigint not null references public.incidents (id) on delete cascade,
  state text not null default 'queued'
    check (state in ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
  tokens integer not null default 0 check (tokens >= 0),
  attempts jsonb not null default '[]'::jsonb
    check (jsonb_typeof(attempts) = 'array' and octet_length(attempts::text) <= 65536),
  diff text check (diff is null or char_length(diff) <= 200000),
  crash_check text check (crash_check is null or char_length(crash_check) <= 20000),
  explanation text check (explanation is null or char_length(explanation) <= 20000),
  replay_result jsonb
    check (replay_result is null or (jsonb_typeof(replay_result) = 'object' and octet_length(replay_result::text) <= 65536)),
  started_at timestamptz,
  finished_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint fix_jobs_time_order check (finished_at is null or started_at is null or finished_at >= started_at)
);
create index fix_jobs_incident_created_idx on public.fix_jobs (incident_id, created_at desc);
create index fix_jobs_state_idx on public.fix_jobs (state) where state in ('queued', 'running');
create trigger fix_jobs_updated_at
  before update on public.fix_jobs
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- uptime_checks: the bookstore app's health over time.
-- ---------------------------------------------------------------------------
create table public.uptime_checks (
  id bigint generated always as identity primary key,
  checked_at timestamptz not null default now(),
  ok boolean not null,
  status_code integer check (status_code is null or status_code between 100 and 599),
  latency_ms integer check (latency_ms is null or latency_ms >= 0),
  error text check (error is null or char_length(error) <= 500)
);
create index uptime_checks_checked_at_idx on public.uptime_checks (checked_at desc);

-- ---------------------------------------------------------------------------
-- commands: dashboard buttons. Allowed users insert; the backend polls unhandled rows and
-- marks them handled (service role). Only a fixed set of names exists.
-- ---------------------------------------------------------------------------
create table public.commands (
  id bigint generated always as identity primary key,
  name text not null
    constraint commands_name_known check (name in ('traffic_start', 'traffic_stop', 'retry_fix')),
  args jsonb not null default '{}'::jsonb
    constraint commands_args_small check (jsonb_typeof(args) = 'object' and octet_length(args::text) <= 1024),
  requested_by uuid default auth.uid() references auth.users (id) on delete set null,
  created_at timestamptz not null default now(),
  handled_at timestamptz,
  result text check (result is null or char_length(result) <= 2000)
);
create index commands_unhandled_idx on public.commands (created_at) where handled_at is null;
create index commands_requested_by_idx on public.commands (requested_by, created_at desc);

-- ---------------------------------------------------------------------------
-- is_allowed(): may the current signed-in user see the dashboard data?
--
-- True only when all hold:
--   * a signed-in user (auth.uid() is set) that exists, is not deleted and not banned;
--   * the JWT's email, lowercased, equals that user's email and is on allowed_emails;
--   * the email is confirmed (auth.users.email_confirmed_at). Supabase Auth sets this after the
--     confirmation link for email/password sign-ups, and for GitHub/Google sign-ins when the
--     provider reports the email as verified, so OAuth users count as confirmed.
--
-- SECURITY DEFINER so it can read auth.users and allowed_emails, which callers cannot;
-- search_path is empty so every name is schema-qualified and cannot be hijacked.
-- ---------------------------------------------------------------------------
create function public.is_allowed()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce((
    select true
      from auth.users as u
      join public.allowed_emails as a
        on a.email = lower(u.email)
     where u.id = auth.uid()
       and u.email_confirmed_at is not null
       and u.deleted_at is null
       and (u.banned_until is null or u.banned_until <= now())
       and lower(u.email) = lower(auth.jwt() ->> 'email')
     limit 1
  ), false);
$$;
comment on function public.is_allowed() is
  'True when the signed-in user''s confirmed email is on public.allowed_emails.';

-- ---------------------------------------------------------------------------
-- Command rate limit: at most 20 commands per user per minute.
-- ---------------------------------------------------------------------------
create function public.limit_command_rate()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.requested_by is not null and (
    select count(*)
      from public.commands
     where requested_by = new.requested_by
       and created_at > now() - interval '1 minute'
  ) >= 20 then
    raise exception 'too many commands, try again in a minute'
      using errcode = 'P0001';
  end if;
  return new;
end;
$$;

create trigger commands_rate_limit
  before insert on public.commands
  for each row execute function public.limit_command_rate();

-- ---------------------------------------------------------------------------
-- Function rights: only signed-in users may call is_allowed(); the trigger functions are not
-- callable by API roles at all.
-- ---------------------------------------------------------------------------
revoke all on function public.is_allowed() from public, anon;
grant execute on function public.is_allowed() to authenticated, service_role;

revoke all on function public.set_updated_at() from public, anon, authenticated;
revoke all on function public.normalize_allowed_email() from public, anon, authenticated;
revoke all on function public.limit_command_rate() from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- Table rights (explicit; start from nothing).
-- ---------------------------------------------------------------------------
revoke all on
  public.allowed_emails, public.incidents, public.incident_events, public.fix_jobs,
  public.uptime_checks, public.commands
  from public, anon, authenticated;

grant select, insert, update, delete on
  public.allowed_emails, public.incidents, public.incident_events, public.fix_jobs,
  public.uptime_checks, public.commands
  to service_role;
grant usage, select on all sequences in schema public to service_role;

grant select on public.incidents, public.incident_events, public.fix_jobs,
  public.uptime_checks, public.commands
  to authenticated;
-- Column-level: a client can only choose the command's name and args. requested_by comes from
-- the default (auth.uid()), handled_at and result are the backend's.
grant insert (name, args) on public.commands to authenticated;

-- ---------------------------------------------------------------------------
-- Row-level security: enabled and forced on every table.
-- ---------------------------------------------------------------------------
alter table public.allowed_emails enable row level security;
alter table public.allowed_emails force row level security;
alter table public.incidents enable row level security;
alter table public.incidents force row level security;
alter table public.incident_events enable row level security;
alter table public.incident_events force row level security;
alter table public.fix_jobs enable row level security;
alter table public.fix_jobs force row level security;
alter table public.uptime_checks enable row level security;
alter table public.uptime_checks force row level security;
alter table public.commands enable row level security;
alter table public.commands force row level security;

-- allowed_emails: no policies, so no API role other than service_role sees or changes a row.

create policy "allowed users read incidents"
  on public.incidents for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users read incident events"
  on public.incident_events for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users read fix jobs"
  on public.fix_jobs for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users read uptime checks"
  on public.uptime_checks for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users read commands"
  on public.commands for select to authenticated
  using ((select public.is_allowed()));

create policy "allowed users insert known commands as themselves"
  on public.commands for insert to authenticated
  with check (
    (select public.is_allowed())
    and requested_by = (select auth.uid())
    and name in ('traffic_start', 'traffic_stop', 'retry_fix')
    and handled_at is null
    and result is null
  );

-- ---------------------------------------------------------------------------
-- Realtime: live updates for the incident list and timeline. Postgres Changes are checked
-- against the SELECT policies above for each subscriber, so only allowed users receive rows.
-- ---------------------------------------------------------------------------
do $$
begin
  if not exists (select 1 from pg_publication where pubname = 'supabase_realtime') then
    create publication supabase_realtime;
  end if;
end;
$$;
alter publication supabase_realtime add table public.incidents, public.incident_events;
