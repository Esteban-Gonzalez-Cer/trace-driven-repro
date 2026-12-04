# Projects: connecting your own apps

A **project** is one of your GitHub repositories plus the deployed server that runs it. When that
server crashes, its Sentry SDK sends the crash report to a small public **receiver** on Supabase;
the backend on your Mac picks it up within seconds and runs the same pipeline as the demo
(incident, fix, sandbox tests, preview with replay, draft PR on that repository).

This guide grows with each step (C1 to C5). Today it covers the receiver (C2).

## The crash receiver (C2)

**What it is.** A Supabase Edge Function (a small program Supabase runs for you on the internet),
`supabase/functions/ingest`. It is the only part of the system the internet can reach. It:

- accepts only `POST .../ingest/api/<project id>/envelope/` (and `/store/`, for older SDKs);
- needs the project's key (in the DSN), compared in constant time; an unknown project and a wrong
  key get the same answer, so nobody can find out which projects exist;
- refuses more than 1 MB, both as sent and once unzipped (so a tiny "zip bomb" cannot grow);
- keeps only crash events (at most 50 items per report), and at most 60 a minute and 500 waiting
  per project; past that it answers "429, try again in 60 seconds", which the SDK respects;
- stores the report as sent. The strict conversion (keep variables only from your app's own code,
  size limits) happens on your Mac, with the same tested code as before.

**The DSN** (the address the Sentry SDK sends crashes to) looks like:

```
https://<project key>@<your project ref>.supabase.co/functions/v1/ingest/<project id>
```

The dashboard will show it, with a copy button, on each project's settings page (C5). The SDK
turns it into `https://<ref>.supabase.co/functions/v1/ingest/api/<project id>/envelope/`.

### Deploying it (your account action)

Once the C2 pull request is merged, from the repository folder:

```bash
npx supabase functions deploy ingest --no-verify-jwt
```

`--no-verify-jwt` is needed because your app's SDK sends its project key, not a Supabase sign-in
token; the function checks that key itself. The function reaches your database with the key
Supabase gives every function; you do not paste any key anywhere.

### Checking it on your Mac (optional, needs Docker)

1. Start the local Supabase: `npx supabase start` (this also serves the function at
   `http://127.0.0.1:54321/functions/v1/ingest`).
2. Add a test repository and project with `psql` (as in `supabase/tests/02_projects.test.sql`),
   and read its `dsn_key`.
3. Send a crash with the Sentry SDK and
   `dsn="http://<dsn_key>@127.0.0.1:54321/functions/v1/ingest/<project id>"`; the event appears in
   `public.raw_events`. A wrong key gets a 401 and stores nothing.
4. `npx supabase stop`, then quit Docker Desktop.

The function's own tests need only Deno: `cd supabase/functions/ingest && deno test`.
