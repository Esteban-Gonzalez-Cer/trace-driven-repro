-- Projects (C1): who can link, edit and delete them; what a project may say; the receiver's limits.
-- Run: npx supabase start && npx supabase test db
begin;
create extension if not exists pgtap with schema extensions;

select plan(49);

insert into auth.users (id, aud, role, email, email_confirmed_at, raw_app_meta_data) values
  ('00000000-0000-0000-0000-0000000000a1', 'authenticated', 'authenticated', 'owner@example.test', now(),
    '{"provider": "email", "providers": ["email"]}'),
  ('00000000-0000-0000-0000-0000000000b1', 'authenticated', 'authenticated', 'stranger@example.test', now(),
    '{"provider": "email", "providers": ["email"]}');

set local role service_role;
insert into public.allowed_emails (email) values ('owner@example.test');
insert into public.github_repos (repo_id, full_name, owner, private, default_branch, installation_id) values
  (201, 'owner/shop', 'owner', false, 'main', 9),
  (202, 'owner/blog', 'owner', true, 'trunk', 9);
reset role;

-- ---------------------------------------------------------------------------
-- The owner links a repository.
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-0000000000a1", "role": "authenticated", "email": "owner@example.test"}', true);

select is((select count(*)::int from public.github_repos), 2, 'owner reads the linked repositories');
select lives_ok(
  $$ insert into public.projects (name, repo_id, branch, server_kind, app_module, public_url)
     values ('shop', 201, 'main', 'asgi', 'shop.main:app', 'https://shop.example.com') $$,
  'owner creates a project'
);
select is((select status::text from public.projects where repo_id = 201), 'checking', 'a new project starts as checking');
select ok((select dsn_key ~ '^[0-9a-f]{48}$' from public.projects where repo_id = 201), 'a new project gets a 48-character DSN key');
select is((select created_by from public.projects where repo_id = 201),
  '00000000-0000-0000-0000-0000000000a1'::uuid, 'the project is recorded as created by the owner');
select is((select python_version || ' ' || lock_file || ' ' || health_path from public.projects where repo_id = 201),
  '3.12 requirements.lock /health', 'defaults: Python 3.12, requirements.lock, /health');

select throws_ok(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url)
     values ('again', 201, 'main', 'a:b', 'https://again.example.com') $$,
  '23505', null, 'one project per repository'
);
select throws_ok(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url)
     values ('ghost', 999, 'main', 'a:b', 'https://ghost.example.com') $$,
  '23503', null, 'a project needs a repository the GitHub App linked'
);
select throws_ok(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url, status)
     values ('blog', 202, 'trunk', 'blog:app', 'https://blog.example.com', 'ready') $$,
  '42501', null, 'owner cannot create a project already marked ready'
);
select throws_ok(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url, dsn_key)
     values ('blog', 202, 'trunk', 'blog:app', 'https://blog.example.com', repeat('a', 48)) $$,
  '42501', null, 'owner cannot choose the DSN key'
);

-- What a project may say (each refused by a check constraint).
select throws_ok(format(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url) values ('blog', 202, 'trunk', 'blog:app', %L) $$, u),
  '23514', null, 'refused public_url ' || u)
  from unnest(array[
    'http://blog.example.com', 'https://127.0.0.1', 'https://localhost', 'https://blog.example.com/path',
    'https://user@blog.example.com', 'https://blog.example.com:8443', 'javascript:alert(1)'
  ]) as u;
select throws_ok(format(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url) values ('blog', 202, 'trunk', %L, 'https://blog.example.com') $$, m),
  '23514', null, 'refused app_module ' || m)
  from unnest(array['blog', 'os.system("rm -rf /"):x', 'blog:app --reload', '1blog:app']) as m;
select throws_ok(format(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url, lock_file) values ('blog', 202, 'trunk', 'blog:app', 'https://blog.example.com', %L) $$, f),
  '23514', null, 'refused lock_file ' || f)
  from unnest(array['../secrets.txt', '/etc/passwd', 'locks//a.txt']) as f;
select throws_ok(format(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url, health_path) values ('blog', 202, 'trunk', 'blog:app', 'https://blog.example.com', %L) $$, h),
  '23514', null, 'refused health_path ' || h)
  from unnest(array['health', '/../admin', '/health?x=1']) as h;
select throws_ok(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url, python_version)
     values ('blog', 202, 'trunk', 'blog:app', 'https://blog.example.com', '2.7') $$,
  '23514', null, 'refused Python 2.7'
);
reset role;

-- ---------------------------------------------------------------------------
-- The backend marks it ready; an edit that changes how it runs sends it back to checking.
-- ---------------------------------------------------------------------------
set local role service_role;
update public.projects set status = 'ready', status_message = 'ok', checked_at = now() where repo_id = 201;
reset role;

set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-0000000000a1", "role": "authenticated", "email": "owner@example.test"}', true);
select lives_ok($$ update public.projects set name = 'shop front' where repo_id = 201 $$, 'owner renames the project');
select is((select status::text from public.projects where repo_id = 201), 'ready', 'renaming keeps it ready');
select lives_ok($$ update public.projects set public_url = 'https://shop2.example.com' where repo_id = 201 $$,
  'owner points the project at another server');
select is((select status::text from public.projects where repo_id = 201), 'checking', 'a new address is checked again');
select throws_ok($$ update public.projects set status = 'ready' $$, '42501', null, 'owner cannot mark a project ready');
select throws_ok($$ update public.projects set dsn_key = repeat('b', 48) $$, '42501', null, 'owner cannot set the DSN key');

reset role;
create temporary table old_key on commit drop as select dsn_key from public.projects where repo_id = 201;
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-0000000000a1", "role": "authenticated", "email": "owner@example.test"}', true);
select lives_ok($$ select public.rotate_dsn_key((select id from public.projects where repo_id = 201)) $$,
  'owner rotates the DSN key');
reset role;
select isnt((select dsn_key from public.projects where repo_id = 201), (select dsn_key from old_key),
  'the DSN key changed');
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-0000000000a1", "role": "authenticated", "email": "owner@example.test"}', true);
select throws_ok($$ select * from public.raw_events $$, '42501', null, 'owner cannot read raw events');
select throws_ok($$ select public.accept_raw_event(1, '{}') $$, '42501', null, 'owner cannot call the receiver''s function');
reset role;

-- ---------------------------------------------------------------------------
-- A stranger sees and changes nothing.
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-0000000000b1", "role": "authenticated", "email": "stranger@example.test"}', true);
select is_empty($$ select * from public.projects $$, 'stranger reads no projects (and no DSN key)');
select is_empty($$ select * from public.github_repos $$, 'stranger reads no repositories');
select throws_ok(
  $$ insert into public.projects (name, repo_id, branch, app_module, public_url)
     values ('mine', 202, 'trunk', 'blog:app', 'https://mine.example.com') $$,
  '42501', null, 'stranger cannot create a project'
);
select throws_ok($$ select public.rotate_dsn_key(1) $$, '42501', null, 'stranger cannot rotate a DSN key');
delete from public.projects;
reset role;
select is((select count(*)::int from public.projects), 1, 'a stranger''s delete removes nothing');

-- ---------------------------------------------------------------------------
-- The receiver's limits (service role, as the ingest function).
-- ---------------------------------------------------------------------------
set local role service_role;
select is(public.accept_raw_event((select id from public.projects where repo_id = 201), '{"event_id": "a"}'), 'ok',
  'an event is accepted');
select is(
  (select array_agg(public.accept_raw_event((select id from public.projects where repo_id = 201), '{}'))
     from generate_series(1, 60))[60],
  'rate_limited', 'the 61st event in a minute is refused');
select is((select count(*)::int from public.raw_events), 60, 'only the first 60 were stored');
delete from public.ingest_minutes;
insert into public.raw_events (project_id, event)
  select (select id from public.projects where repo_id = 201), '{}' from generate_series(1, 440);
select is(public.accept_raw_event((select id from public.projects where repo_id = 201), '{}'), 'backlog_full',
  'with 500 events waiting, more are refused');
reset role;

-- Deleting a project removes what belongs to it.
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-0000000000a1", "role": "authenticated", "email": "owner@example.test"}', true);
select lives_ok($$ delete from public.projects where repo_id = 201 $$, 'owner deletes the project');
reset role;
select is((select count(*)::int from public.raw_events), 0, 'its raw events are gone too');

select * from finish();
rollback;
