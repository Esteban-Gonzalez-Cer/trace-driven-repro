# The live demo (Phase 6)

The studies (docs/WRITEUP.md) measured how often the AI fixes real bugs. The live demo shows the
same pipeline working on a running app: a crash on a server becomes, within minutes, a tested
fix in a draft pull request that a person reviews.

**What it proves, and what it does not.** The demo's bugs were planted by us, in our own app, and
are fixed by the same family of model. It shows the plumbing end to end; it says nothing about
accuracy, which the studies measure.

## The parts

```
your app (anywhere) --Sentry SDK--> Supabase receiver "ingest" --> raw_events
                                                                      | pulled every 2 s
dashboard (Vercel) -- sign-in, allow-list --> Supabase tables <------ backend on your Mac
       | "Connect GitHub"                                             | GitHub App key (stays here)
       v                                                              | 1-hour, one-repo tokens
github.com/apps/<slug>                                 api.github.com -+ clone, check, draft PR
```

- **Your app**: a Python web app with the Sentry SDK pointed at its project's DSN.
- **The receiver**: a small Supabase function, the only part the internet can reach.
- **The backend on your Mac**: pulls crash reports and dashboard buttons from Supabase, checks
  projects, health-checks servers, and runs the fix: rebuild the crashed version, Pipeline B2,
  the sandbox tests, a preview with the crashing request replayed, and a draft PR. It accepts
  no connection from the internet.
- **The dashboard**: projects, uptime, incidents and each fix's live timeline.

## Guides, in order

1. [docs/demo/SUPABASE.md](demo/SUPABASE.md): the database, sign-in and the allow-list.
2. [docs/demo/DASHBOARD.md](demo/DASHBOARD.md): the dashboard, on your Mac and on Vercel.
3. [docs/demo/PROJECTS.md](demo/PROJECTS.md): the GitHub App, connecting a project, and the
   bookstore demo as the first one (with the traffic simulator).
4. [docs/demo/BUGS.md](demo/BUGS.md): the bookstore's planted bugs (the answer key; never shown
   to the model).

## Running it

```bash
make demo-backend FIX=1 PUBLISH=1
```

`FIX=1` uses Docker and the Claude plan (at most 10 fixes a day, one at a time); `PUBLISH=1`
opens draft PRs with the GitHub App. Add `PROJECT=<N>` to watch the bookstore copy on this Mac
and run its traffic. When you are done, stop it with Ctrl-C and quit Docker Desktop.

The older single-bug webhook demo (`make demo-serve`, `make demo-send`) still runs Pipeline B2 on
a benchmark bug's stored crash and only prints the result.

## Limits

See docs/LIMITATIONS.md: Python web apps only; a crash can be fixed only if its report names
the deployed commit (`release`); the replay sends one request to a fresh app; draft PRs on
private repositories need a paid GitHub plan.
