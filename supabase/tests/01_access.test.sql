-- Access checks: who can read and write what, acting as each kind of caller.
-- Run: npx supabase start && npx supabase test db
--
-- Callers are simulated the way PostgREST does it: SET ROLE to the API role and put the JWT
-- claims in request.jwt.claims (auth.uid() and auth.jwt() read them).
begin;
create extension if not exists pgtap with schema extensions;

select plan(58);

-- ---------------------------------------------------------------------------
-- Users (inserted directly into auth.users, as Supabase Auth would).
-- ---------------------------------------------------------------------------
insert into auth.users (id, aud, role, email, email_confirmed_at, raw_app_meta_data) values
  ('00000000-0000-0000-0000-00000000000a', 'authenticated', 'authenticated', 'Owner@Example.test', now(),
    '{"provider": "email", "providers": ["email"]}'),
  ('00000000-0000-0000-0000-00000000000b', 'authenticated', 'authenticated', 'stranger@example.test', now(),
    '{"provider": "email", "providers": ["email"]}'),
  ('00000000-0000-0000-0000-00000000000c', 'authenticated', 'authenticated', 'pending@example.test', null,
    '{"provider": "email", "providers": ["email"]}'),
  ('00000000-0000-0000-0000-00000000000d', 'authenticated', 'authenticated', 'oauth@example.test', now(),
    '{"provider": "github", "providers": ["github"]}');

-- ---------------------------------------------------------------------------
-- Data written by the backend (service role).
-- ---------------------------------------------------------------------------
set local role service_role;
select lives_ok(
  $$ insert into public.allowed_emails (email) values ('  OWNER@example.test '), ('pending@example.test'), ('oauth@example.test') $$,
  'service role can add allowed emails'
);
select lives_ok(
  $$ insert into public.github_repos (repo_id, full_name, owner, private, default_branch, installation_id)
     values (101, 'owner/books', 'owner', false, 'main', 7) $$,
  'service role can record a repository'
);
select lives_ok(
  $$ insert into public.projects (id, name, repo_id, branch, app_module, public_url)
     overriding system value
     values (1, 'books', 101, 'main', 'app.main:app', 'https://books.example.com') $$,
  'service role can create a project'
);
select lives_ok(
  $$ insert into public.incidents (id, project_id, fingerprint, exception_type, message, file, function, status, release_sha, pr_url)
     overriding system value
     values (1, 1, 'fp-1', 'KeyError', 'isbn', 'app/books.py', 'get_book', 'fixing', 'abc1234', null) $$,
  'service role can insert an incident'
);
select lives_ok(
  $$ insert into public.incident_events (incident_id, step, state, message, details)
     values (1, 'intake', 'succeeded', 'crash received', '{"events": 1}') $$,
  'service role can insert an incident event'
);
select lives_ok(
  $$ insert into public.fix_jobs (incident_id, state, tokens, attempts) values (1, 'running', 1200, '[{"n": 1}]') $$,
  'service role can insert a fix job'
);
select lives_ok(
  $$ insert into public.uptime_checks (project_id, ok, status_code, latency_ms) values (1, true, 200, 31) $$,
  'service role can insert an uptime check'
);
select lives_ok(
  $$ update public.incidents set status = 'pr_opened', pr_url = 'https://github.com/o/r/pull/1' where id = 1 $$,
  'service role can update an incident'
);
select throws_ok(
  $$ insert into public.commands (name) values ('drop_database') $$,
  '23514', null,
  'a command with an unknown name is refused even for the service role (check constraint)'
);
select throws_ok(
  $$ update public.incidents set pr_url = 'javascript:alert(1)' where id = 1 $$,
  '23514', null,
  'a non-https PR link is refused'
);
reset role;

select is(
  (select array_agg(email order by email) from public.allowed_emails),
  array['oauth@example.test', 'owner@example.test', 'pending@example.test'],
  'allowed emails are stored trimmed and lowercased'
);

-- ---------------------------------------------------------------------------
-- anon: no rights at all.
-- ---------------------------------------------------------------------------
set local role anon;
select set_config('request.jwt.claims', '{"role": "anon"}', true);
select throws_ok($$ select * from public.incidents $$, '42501', null, 'anon cannot read incidents');
select throws_ok($$ select * from public.incident_events $$, '42501', null, 'anon cannot read incident events');
select throws_ok($$ select * from public.fix_jobs $$, '42501', null, 'anon cannot read fix jobs');
select throws_ok($$ select * from public.uptime_checks $$, '42501', null, 'anon cannot read uptime checks');
select throws_ok($$ select * from public.commands $$, '42501', null, 'anon cannot read commands');
select throws_ok($$ select * from public.allowed_emails $$, '42501', null, 'anon cannot read allowed emails');
select throws_ok($$ select public.is_allowed() $$, '42501', null, 'anon cannot call is_allowed()');
select throws_ok(
  $$ insert into public.commands (name) values ('traffic_start') $$,
  '42501', null, 'anon cannot insert commands'
);
reset role;

-- ---------------------------------------------------------------------------
-- A signed-in stranger (confirmed, not on the list): sees nothing, writes nothing.
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-00000000000b", "role": "authenticated", "email": "stranger@example.test"}', true);
select is(public.is_allowed(), false, 'stranger: is_allowed() is false');
select is_empty($$ select * from public.incidents $$, 'stranger reads no incidents');
select is_empty($$ select * from public.incident_events $$, 'stranger reads no incident events');
select is_empty($$ select * from public.fix_jobs $$, 'stranger reads no fix jobs');
select is_empty($$ select * from public.uptime_checks $$, 'stranger reads no uptime checks');
select throws_ok($$ select * from public.allowed_emails $$, '42501', null, 'stranger cannot read allowed emails');
select throws_ok(
  $$ insert into public.commands (name) values ('traffic_start') $$,
  '42501', null, 'stranger cannot insert a command'
);
select throws_ok(
  $$ insert into public.allowed_emails (email) values ('stranger@example.test') $$,
  '42501', null, 'stranger cannot add themselves to the allow-list'
);
reset role;

-- A stranger whose JWT claims the owner's email (but whose account email differs) is refused.
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-00000000000b", "role": "authenticated", "email": "owner@example.test"}', true);
select is(public.is_allowed(), false, 'a JWT email that does not match the account is not allowed');
select is_empty($$ select * from public.incidents $$, 'mismatched-email caller reads no incidents');
reset role;

-- ---------------------------------------------------------------------------
-- On the list but email not confirmed: sees nothing, writes nothing.
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-00000000000c", "role": "authenticated", "email": "pending@example.test"}', true);
select is(public.is_allowed(), false, 'unconfirmed: is_allowed() is false');
select is_empty($$ select * from public.incidents $$, 'unconfirmed user reads no incidents');
select is_empty($$ select * from public.fix_jobs $$, 'unconfirmed user reads no fix jobs');
select throws_ok(
  $$ insert into public.commands (name) values ('traffic_start') $$,
  '42501', null, 'unconfirmed user cannot insert a command'
);
reset role;

-- ---------------------------------------------------------------------------
-- The allowed, confirmed owner (account email in mixed case).
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-00000000000a", "role": "authenticated", "email": "Owner@Example.test"}', true);
select is(public.is_allowed(), true, 'owner: is_allowed() is true');
select is((select count(*)::int from public.incidents), 1, 'owner reads incidents');
select is((select count(*)::int from public.incident_events), 1, 'owner reads incident events');
select is((select count(*)::int from public.fix_jobs), 1, 'owner reads fix jobs');
select is((select count(*)::int from public.uptime_checks), 1, 'owner reads uptime checks');
select throws_ok($$ select * from public.allowed_emails $$, '42501', null, 'owner cannot read the allow-list through the API');

select lives_ok(
  $$ insert into public.commands (name) values ('traffic_start') $$,
  'owner can insert traffic_start'
);
select lives_ok(
  $$ insert into public.commands (name, args) values ('retry_fix', '{"incident_id": 1}') $$,
  'owner can insert retry_fix with args'
);
select is(
  (select array_agg(distinct requested_by) from public.commands),
  array['00000000-0000-0000-0000-00000000000a'::uuid],
  'commands are recorded as requested by the owner'
);
select throws_ok(
  $$ insert into public.commands (name) values ('drop_database') $$,
  '42501', null, 'a command with an unknown name is refused (policy)'
);
select throws_ok(
  $$ insert into public.commands (name, args) values ('traffic_stop', '"not an object"') $$,
  '23514', null, 'command args must be a JSON object'
);
select throws_ok(
  format($$ insert into public.commands (name, args) values ('traffic_stop', '{"x": "%s"}') $$, repeat('a', 2000)),
  '23514', null, 'command args larger than 1 KB are refused'
);
select throws_ok(
  $$ insert into public.commands (name, requested_by) values ('traffic_stop', '00000000-0000-0000-0000-00000000000b') $$,
  '42501', null, 'owner cannot insert a command on behalf of someone else'
);
select throws_ok(
  $$ insert into public.commands (name, handled_at) values ('traffic_stop', now()) $$,
  '42501', null, 'owner cannot pre-mark a command as handled'
);
select throws_ok(
  $$ update public.commands set result = 'done' $$,
  '42501', null, 'owner cannot update commands'
);
select throws_ok(
  $$ delete from public.commands $$,
  '42501', null, 'owner cannot delete commands'
);
select throws_ok(
  $$ insert into public.incidents (project_id, fingerprint, exception_type) values (1, 'fp-x', 'ValueError') $$,
  '42501', null, 'owner cannot insert incidents'
);
select throws_ok(
  $$ update public.incidents set status = 'not_fixed' $$,
  '42501', null, 'owner cannot update incidents'
);
select throws_ok(
  $$ delete from public.uptime_checks $$,
  '42501', null, 'owner cannot delete uptime checks'
);
select throws_ok(
  $$ insert into public.allowed_emails (email) values ('friend@example.test') $$,
  '42501', null, 'owner cannot add to the allow-list through the API'
);
reset role;

-- ---------------------------------------------------------------------------
-- A GitHub sign-in whose verified email is on the list counts as confirmed.
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-00000000000d", "role": "authenticated", "email": "oauth@example.test"}', true);
select is(public.is_allowed(), true, 'OAuth user with a verified listed email is allowed');
select is((select count(*)::int from public.incidents), 1, 'OAuth user reads incidents');
reset role;

-- ---------------------------------------------------------------------------
-- Rate limit: 20 commands a minute per user.
-- ---------------------------------------------------------------------------
set local role authenticated;
select set_config('request.jwt.claims',
  '{"sub": "00000000-0000-0000-0000-00000000000d", "role": "authenticated", "email": "oauth@example.test"}', true);
select lives_ok(
  $$ insert into public.commands (name) select 'traffic_stop' from generate_series(1, 20) $$,
  'twenty commands in a minute are accepted'
);
select throws_ok(
  $$ insert into public.commands (name) values ('traffic_stop') $$,
  'P0001', 'too many commands, try again in a minute',
  'the twenty-first command in a minute is refused'
);
reset role;

-- ---------------------------------------------------------------------------
-- The backend marks commands handled.
-- ---------------------------------------------------------------------------
set local role service_role;
select lives_ok(
  $$ update public.commands set handled_at = now(), result = 'ok' where handled_at is null $$,
  'service role can mark commands handled'
);
reset role;

select * from finish();
rollback;
