-- Audit D: the receiver's tighter limits, the hourly cleanup, and who may call it.
-- Run: npx supabase start && npx supabase test db
begin;
create extension if not exists pgtap with schema extensions;

select plan(13);

insert into auth.users (id, aud, role, email, email_confirmed_at, raw_app_meta_data) values
  ('00000000-0000-0000-0000-0000000000a1', 'authenticated', 'authenticated', 'owner@example.test', now(),
    '{"provider": "email", "providers": ["email"]}');

set local role service_role;
insert into public.allowed_emails (email) values ('owner@example.test');
insert into public.github_repos (repo_id, full_name, owner, private, default_branch, installation_id) values
  (301, 'owner/one', 'owner', false, 'main', 9),
  (302, 'owner/two', 'owner', false, 'main', 9);
insert into public.projects (name, repo_id, branch, server_kind, app_module, public_url, created_by) values
  ('one', 301, 'main', 'asgi', 'app:app', 'https://one.example.com', '00000000-0000-0000-0000-0000000000a1'),
  ('two', 302, 'main', 'asgi', 'app:app', 'https://two.example.com', '00000000-0000-0000-0000-0000000000a1');

-- ---------------------------------------------------------------------------
-- Per project: at most 100 waiting.
-- ---------------------------------------------------------------------------
insert into public.raw_events (project_id, event)
  select (select id from public.projects where repo_id = 301), '{}' from generate_series(1, 99);
select is(public.accept_raw_event((select id from public.projects where repo_id = 301), '{}'), 'ok',
  'the 100th waiting report is accepted');
select is(public.accept_raw_event((select id from public.projects where repo_id = 301), '{}'), 'backlog_full',
  'the 101st is refused');
select is(public.accept_raw_event((select id from public.projects where repo_id = 302), '{}'), 'ok',
  'another project is not affected');

-- ---------------------------------------------------------------------------
-- In total: at most 50 MB waiting, across projects.
-- ---------------------------------------------------------------------------
delete from public.raw_events;
delete from public.ingest_minutes;
-- 60 reports of about 0.9 MB of random text each (random, so storage cannot shrink them).
insert into public.raw_events (project_id, event)
  select (select id from public.projects where repo_id = 302),
         jsonb_build_object('pad', (select string_agg(md5(random()::text || g::text || n::text), '')
                                      from generate_series(1, 28000) n))
  from generate_series(1, 60) g;
select ok((select sum(pg_column_size(event)) from public.raw_events) > 52428800 - 1000000,
  'the waiting reports are close to 50 MB');
select is(public.accept_raw_event((select id from public.projects where repo_id = 301),
  jsonb_build_object('pad', repeat('x', 2000000))), 'backlog_full',
  'a report that would pass 50 MB in total is refused, even for a project with nothing waiting');

-- ---------------------------------------------------------------------------
-- The cleanup.
-- ---------------------------------------------------------------------------
delete from public.raw_events;
insert into public.raw_events (project_id, event, received_at) values
  ((select id from public.projects where repo_id = 301), '{}', now() - interval '3 days'),
  ((select id from public.projects where repo_id = 301), '{}', now());
insert into public.uptime_checks (project_id, ok, checked_at) values
  ((select id from public.projects where repo_id = 301), true, now() - interval '8 days'),
  ((select id from public.projects where repo_id = 301), true, now());
insert into public.ingest_minutes (project_id, minute, events) values
  ((select id from public.projects where repo_id = 301), date_trunc('minute', now() - interval '2 days'), 1);
insert into public.commands (name, args, created_at, handled_at) values
  ('sync_repos', '{}', now() - interval '40 days', now() - interval '40 days'),
  ('sync_repos', '{}', now(), now()),
  ('sync_repos', '{}', now() - interval '40 days', null);

select is(public.prune_old_rows(),
  '{"uptime_checks": 1, "ingest_minutes": 1, "commands": 1, "raw_events": 1}'::jsonb,
  'old rows are deleted');
select is((select count(*)::int from public.uptime_checks), 1, 'recent health checks stay');
select is((select count(*)::int from public.raw_events), 1, 'a recent waiting report stays');
select is((select count(*)::int from public.commands), 2, 'recent and unhandled commands stay');
select is(public.prune_old_rows(),
  '{"uptime_checks": 0, "ingest_minutes": 0, "commands": 0, "raw_events": 0}'::jsonb,
  'a second run deletes nothing');
reset role;

-- ---------------------------------------------------------------------------
-- Who may call them.
-- ---------------------------------------------------------------------------
select ok(not has_function_privilege('anon', 'public.prune_old_rows()', 'execute'),
  'anon cannot run the cleanup');
select ok(not has_function_privilege('authenticated', 'public.prune_old_rows()', 'execute'),
  'signed-in users cannot run the cleanup');
select ok(not has_function_privilege('authenticated', 'public.accept_raw_event(bigint, jsonb)', 'execute'),
  'signed-in users still cannot store raw events');

select * from finish();
rollback;
