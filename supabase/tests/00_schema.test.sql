-- Structure checks: RLS on every table, function security, grants, Realtime.
-- Run: npx supabase start && npx supabase test db
begin;
create extension if not exists pgtap with schema extensions;

select plan(27);

-- Every table in public has row-level security enabled AND forced (also catches tables added
-- later without RLS).
select is(
  (select count(*)::int from pg_class c join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public' and c.relkind in ('r', 'p')),
  6,
  'public has exactly the six demo tables'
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
      where table_schema = 'public' and grantee = 'authenticated' and privilege_type <> 'SELECT' $$,
  'authenticated has no table-wide write privileges'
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

-- Policies exist only for authenticated, and only SELECT plus the one INSERT on commands.
select is_empty(
  $$ select tablename, policyname from pg_policies
      where schemaname = 'public' and (roles <> array['authenticated']::name[] or cmd not in ('SELECT', 'INSERT')) $$,
  'every policy is for authenticated and is SELECT or INSERT'
);
select is(
  (select array_agg(tablename::text order by tablename) from pg_policies where schemaname = 'public' and cmd = 'INSERT'),
  array['commands'],
  'the only INSERT policy is on commands'
);
select is_empty(
  $$ select policyname from pg_policies where schemaname = 'public' and tablename = 'allowed_emails' $$,
  'allowed_emails has no policies'
);

-- Realtime publishes incidents and incident_events (and nothing else from public).
select is(
  (select array_agg(tablename::text order by tablename) from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public'),
  array['incident_events', 'incidents'],
  'Realtime publishes incidents and incident_events only'
);

-- Status enum.
select enum_has_labels('public', 'incident_status',
  array['new', 'fixing', 'fixed_preview', 'pr_opened', 'not_fixed'],
  'incident_status has the five states');
select col_is_unique('public', 'incidents', 'fingerprint', 'incident fingerprint is unique');

select * from finish();
rollback;
