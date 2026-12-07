-- Audit D (2026-12-06): the public receiver cannot fill the database, and rows that only ever
-- grew are cleaned up. Run by the owner with `npx supabase db push`.

-- ---------------------------------------------------------------------------
-- Receiver limits. Per project: 60 events a minute (unchanged) and at most 100 waiting (was
-- 500). In total, across all projects: at most 50 MB of reports waiting, measured as stored
-- (pg_column_size, which does not unpack them). Past either, 'backlog_full': the receiver
-- answers 429 and the SDK waits. `create or replace` keeps the grants; they are restated below.
-- ---------------------------------------------------------------------------
create or replace function public.accept_raw_event(p_project bigint, p_event jsonb)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  counted integer;
begin
  if (select count(*) from public.raw_events where project_id = p_project) >= 100 then
    return 'backlog_full';
  end if;
  if (select coalesce(sum(pg_column_size(event)), 0) from public.raw_events)
       + pg_column_size(p_event) > 52428800 then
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

revoke all on function public.accept_raw_event(bigint, jsonb) from public, anon, authenticated;
grant execute on function public.accept_raw_event(bigint, jsonb) to service_role;

-- ---------------------------------------------------------------------------
-- Cleanup, called by the backend every hour (service role only). Deletes:
--   health checks older than 7 days, per-minute counters older than 1 day, handled dashboard
--   commands older than 30 days, and crash reports still waiting after 2 days (the backend was
--   off; they may hold an app's request data, so they do not stay).
-- Incidents, their timelines and fix jobs are kept: they are the record of what happened.
-- ---------------------------------------------------------------------------
create function public.prune_old_rows()
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  uptime integer;
  minutes integer;
  handled integer;
  waiting integer;
begin
  delete from public.uptime_checks where checked_at < now() - interval '7 days';
  get diagnostics uptime = row_count;
  delete from public.ingest_minutes where minute < now() - interval '1 day';
  get diagnostics minutes = row_count;
  delete from public.commands where handled_at < now() - interval '30 days';
  get diagnostics handled = row_count;
  delete from public.raw_events where received_at < now() - interval '2 days';
  get diagnostics waiting = row_count;
  return jsonb_build_object('uptime_checks', uptime, 'ingest_minutes', minutes,
                            'commands', handled, 'raw_events', waiting);
end;
$$;

revoke all on function public.prune_old_rows() from public, anon, authenticated;
grant execute on function public.prune_old_rows() to service_role;
