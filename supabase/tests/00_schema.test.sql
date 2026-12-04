-- Structure checks: RLS on every table, function security, grants, Realtime.
-- Run: npx supabase start && npx supabase test db
begin;
create extension if not exists pgtap with schema extensions;

select plan(39);

-- Every table in public has row-level security enabled AND forced (also catches tables added
-- later without RLS).
select is(
  (select count(*)::int from pg_class c join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public' and c.relkind in ('r', 'p')),
  10,
  'public has exactly the ten demo tables'
);
select is_empty(
  $$ select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
      where n.nspname = 'public' and c.relkind in ('r', 'p')
        and not (c.relrowsecurity and c.relforcerowsecurity) $$,
  'every public table has RLS enabled and forced'
);

-- is_allowed(): security definer, empty search_path, not callable by anon.
select is(
  (select prosecdef from pg_proc where oid = 'public.is_allowed()'::regprocedure),
  true,
  'is_allowed() is SECURITY DEFINER'
);
select is(
  (select proconfig from pg_proc where oid = 'public.is_allowed()'::regprocedure),
  array['search_path=""'],
  'is_allowed() pins an empty search_path'
);
select ok(not has_function_privilege('anon', 'public.is_allowed()', 'execute'), 'anon cannot execute is_allowed()');
select ok(has_function_privilege('authenticated', 'public.is_allowed()', 'execute'), 'authenticated can execute is_allowed()');
select ok(not has_function_privilege('authenticated', 'public.limit_command_rate()', 'execute'), 'authenticated cannot execute the rate-limit trigger function');
select ok(not has_function_privilege('anon', 'public.normalize_allowed_email()', 'execute'), 'anon cannot execute the email trigger function');

-- Every function in public pins its search_path.
select is_empty(
  $$ select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
      where n.nspname = 'public' and (p.proconfig is null or not ('search_path=""' = any (p.proconfig))) $$,
  'every public function sets search_path to empty'
);

-- anon has no rights on any table.
select is_empty(
  $$ select table_name, privilege_type from information_schema.role_table_grants
      where table_schema = 'public' and grantee in ('anon', 'PUBLIC') $$,
  'anon and PUBLIC have no table privileges'
);

-- authenticated: only SELECT on data tables, nothing on allowed_emails.
select is_empty(
  $$ select table_name, privilege_type from information_schema.role_table_grants
      where table_schema = 'public' and grantee = 'authenticated' and privilege_type <> 'SELECT'
        and not (table_name = 'projects' and privilege_type = 'DELETE') $$,
  'authenticated has no table-wide write privileges (except deleting a project)'
);
select ok(not has_table_privilege('authenticated', 'public.allowed_emails', 'select'), 'authenticated cannot select allowed_emails');
select ok(not has_table_privilege('authenticated', 'public.allowed_emails', 'insert'), 'authenticated cannot insert allowed_emails');
select ok(not has_table_privilege('authenticated', 'public.incidents', 'insert'), 'authenticated cannot insert incidents');
select ok(not has_table_privilege('authenticated', 'public.commands', 'update'), 'authenticated cannot update commands');
select ok(not has_table_privilege('authenticated', 'public.commands', 'delete'), 'authenticated cannot delete commands');
select ok(has_column_privilege('authenticated', 'public.commands', 'name', 'insert'), 'authenticated can insert a command name');
select ok(has_column_privilege('authenticated', 'public.commands', 'args', 'insert'), 'authenticated can insert command args');
select ok(not has_column_privilege('authenticated', 'public.commands', 'requested_by', 'insert'), 'authenticated cannot choose requested_by');
select ok(not has_column_privilege('authenticated', 'public.commands', 'handled_at', 'insert'), 'authenticated cannot set handled_at');
select ok(not has_column_privilege('authenticated', 'public.commands', 'result', 'insert'), 'authenticated cannot set result');

-- Policies exist only for authenticated; writes only on commands (insert) and projects.
select is_empty(
  $$ select tablename, policyname from pg_policies
      where schemaname = 'public' and (roles <> array['authenticated']::name[]
        or (cmd <> 'SELECT' and not (tablename = 'commands' and cmd = 'INSERT')
            and not (tablename = 'projects' and cmd in ('INSERT', 'UPDATE', 'DELETE')))) $$,
  'every policy is for authenticated; writes only on commands and projects'
);
select is(
  (select array_agg(tablename::text order by tablename) from pg_policies where schemaname = 'public' and cmd = 'INSERT'),
  array['commands', 'projects'],
  'INSERT policies exist only on commands and projects'
);
select is_empty(
  $$ select policyname from pg_policies where schemaname = 'public' and tablename in ('raw_events', 'ingest_minutes') $$,
  'raw_events and ingest_minutes have no policies'
);
select is_empty(
  $$ select policyname from pg_policies where schemaname = 'public' and tablename = 'allowed_emails' $$,
  'allowed_emails has no policies'
);

-- Realtime publishes incidents and incident_events (and nothing else from public).
select is(
  (select array_agg(tablename::text order by tablename) from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public'),
  array['incident_events', 'incidents', 'projects'],
  'Realtime publishes incidents, incident_events and projects only'
);

-- Status enum.
select enum_has_labels('public', 'incident_status',
  array['new', 'fixing', 'fixed_preview', 'pr_opened', 'not_fixed'],
  'incident_status has the five states');
select col_is_unique('public', 'incidents', array['project_id', 'fingerprint'],
  'an incident fingerprint is unique per project');

-- Projects: the receiver's function and the raw events are the service role's only.
select ok(not has_function_privilege('authenticated', 'public.accept_raw_event(bigint, jsonb)', 'execute'),
  'authenticated cannot call accept_raw_event');
select ok(not has_function_privilege('anon', 'public.accept_raw_event(bigint, jsonb)', 'execute'),
  'anon cannot call accept_raw_event');
select ok(has_function_privilege('service_role', 'public.accept_raw_event(bigint, jsonb)', 'execute'),
  'the service role can call accept_raw_event');
select ok(not has_function_privilege('anon', 'public.rotate_dsn_key(bigint)', 'execute'),
  'anon cannot rotate a DSN key');
select ok(not has_table_privilege('authenticated', 'public.raw_events', 'select'), 'authenticated cannot read raw events');
select ok(not has_table_privilege('authenticated', 'public.ingest_minutes', 'select'), 'authenticated cannot read ingest counts');
select ok(not has_table_privilege('authenticated', 'public.github_repos', 'insert'), 'authenticated cannot add repos');
select ok(not has_column_privilege('authenticated', 'public.projects', 'dsn_key', 'insert'), 'authenticated cannot choose a DSN key');
select ok(not has_column_privilege('authenticated', 'public.projects', 'dsn_key', 'update'), 'authenticated cannot change a DSN key');
select ok(not has_column_privilege('authenticated', 'public.projects', 'status', 'update'), 'authenticated cannot set a project status');
select ok(not has_column_privilege('authenticated', 'public.projects', 'repo_id', 'update'), 'authenticated cannot move a project to another repo');

select * from finish();
rollback;
