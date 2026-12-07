# Projects: connecting your own apps

A **project** is one of your GitHub repositories plus the deployed server that runs it. When that
server crashes, its Sentry SDK sends the crash report to a small public **receiver** on Supabase;
the backend on your Mac picks it up within seconds and runs the same pipeline as the demo
(incident, fix, sandbox tests, preview with replay, draft PR on that repository).

What a project can be: a **Python web app** (FastAPI, Starlette, Django, Flask...) in a
repository **you own** (not an organization's, not a fork, not archived), with a **pinned lock
file** (every package as `name==version`) that includes `pytest`, `sentry-sdk` and its server
(`uvicorn` or `gunicorn`), and a `pyproject.toml` or `setup.py`.

## One-time setup (your account actions)

Words used below:

- **GitHub App**: a "robot account" you create on GitHub. You choose exactly which of your
  repositories it may touch, and it can do only what its permissions allow.
- **Private key**: the App's password, a `.pem` file. Whoever has it can act as the App, so it
  stays on your Mac only, readable only by you.
- **Slug**: the App's short name in its web address (`github.com/apps/<slug>`). It is public.

### 1. Create the GitHub App

On GitHub: your picture, **Settings**, **Developer settings**, **GitHub Apps**, **New GitHub
App**.

1. **Name**: anything free, for example `trace-driven-repro`. The slug is made from it.
2. **Homepage URL**: your dashboard's address (for example `https://<your-app>.vercel.app`).
3. **Callback URL**: leave empty. Leave "Request user authorization (OAuth) during
   installation" **off**.
4. **Setup URL**: `https://<your dashboard>/projects/new`, and tick **Redirect on update**.
   After you pick repositories, GitHub sends you back there and the page refreshes the list.
5. **Webhook**: untick **Active**. (Nothing is sent to your Mac; it asks GitHub itself.)
6. **Repository permissions**, and nothing else:
   - **Contents: Read and write** (read the code, push the fix branch);
   - **Pull requests: Read and write** (open the draft PR);
   - **Metadata: Read-only** (GitHub adds it).
7. **Where can this GitHub App be installed?** **Only on this account**.
8. **Create GitHub App**. Note the **App ID** at the top of the page.

### 2. Its private key, on your Mac only

On the App's settings, in the left menu: **Credentials**, then **Key pairs**, then **New key**.
A `.pem` file downloads. GitHub keeps only its public half, so this file is the only copy. Then,
in Terminal:

```bash
mkdir -p ~/.config/tracerepro && mv ~/Downloads/<the file>.pem ~/.config/tracerepro/github-app.pem
```

```bash
chmod 600 ~/.config/tracerepro/github-app.pem
```

The backend refuses the key if anyone else can read it, if it is a link, or if it is weaker than
2048 bits. Never put it in the repository, Supabase or Vercel.

Then add to the repository's `.env` (never committed):

```
GITHUB_APP_ID=<the App ID>
GITHUB_APP_KEY_FILE=~/.config/tracerepro/github-app.pem
GITHUB_OWNER=<your GitHub login>
```

The old `GITHUB_DEMO_TOKEN`, `DEMO_REPO` and `DEMO_BASE` lines are no longer read; delete them,
and delete that token on GitHub (**Settings**, **Developer settings**, **Personal access
tokens**).

### 3. The dashboard

Add the App's slug to `dashboard/.env.local` and to Vercel (**Project**, **Settings**,
**Environment Variables**), then redeploy:

```
VITE_GITHUB_APP_SLUG=<the slug>
```

### 4. The database and the receiver

From the repository folder, once this branch is merged:

```bash
npx supabase db push
```

```bash
npx supabase functions deploy ingest --no-verify-jwt
```

## Connecting a project

1. Start the backend on your Mac: `make demo-backend` (add `FIX=1 PUBLISH=1` to fix crashes and
   open draft PRs).
2. On the dashboard, **New project**, then **Connect GitHub**. On GitHub choose **Only select
   repositories** and pick yours. GitHub sends you back and the list refreshes (or press
   **Refresh list**).
3. **Import** a repository and fill in how it runs: branch, Python version, lock file, server
   (ASGI or WSGI), the app as `module:attribute` (for example `app.main:app`), its health path
   and its public address (`https://` and a host name only). **Create project**.
4. The project shows **Checking...** while your Mac checks the repository: you own it, it is not
   a fork or archived, the branch exists, the lock file is pinned and has pytest, sentry-sdk and
   the server, and `pyproject.toml` or `setup.py` exists. Then **Ready**, or **Needs attention**
   with what is missing. Editing how it is built or run checks it again.
5. **Settings** shows the project's **DSN** and the setup lines. Put them in your app (they set
   `release` to the deployed commit, from Render, Railway or Vercel's own variable, or
   `GIT_COMMIT_SHA` elsewhere): without the commit, a crash cannot be fixed, because the Mac must
   rebuild exactly that version.

From then on: every 10 seconds the Mac checks `https://<your address><health path>` (any 2xx is
"up"), and a crash becomes an incident within seconds.

**Rotate key** makes a new DSN at once; the old one stops working, so update your app.
**Delete project** asks for its name and removes its incidents and checks too. Removing a
repository from the App on GitHub (then **Refresh list**) also stops everything for it.

## What the Mac does with the App's key

- It never sends the key anywhere. It signs a 9-minute pass with it, and trades that pass, for
  each job, for a **1-hour token limited to that one repository** and to the permissions above.
  Tokens stay in memory, are never written to disk or to Supabase, and are removed from error
  messages.
- It lists only repositories whose owner is `GITHUB_OWNER` (a person, not an organization), not
  forks, not archived, and looks each up again by its GitHub number before using it, so a
  renamed or transferred repository is caught.
- A private repository is cloned with the token passed to git through its environment, never in
  the address or the clone's saved settings, and git may not follow a redirect with it. The
  sandbox (Docker) never receives a token.
- Pull requests are always **drafts**, on a new branch, never merged.

**Private repositories and draft PRs.** GitHub allows draft pull requests on private
repositories only on paid plans (GitHub Pro, Team or Enterprise); on GitHub Free the backend's
draft PR on a private repository is refused by GitHub, and the incident's timeline says so. Public
repositories work on every plan.

## The bookstore demo as the first project

[bookstore-demo](https://github.com/Esteban-Gonzalez-Cer/bookstore-demo) is our own app, with six
planted bugs (answer key in [BUGS.md](BUGS.md)). As a project:

| Field | Value |
|---|---|
| Branch | `main` |
| Python | `3.12` |
| Lock file | `requirements.lock` |
| Server | ASGI |
| App | `bookstore.main:app` |
| Health path | `/health` |
| Address | where you deployed it (for example a free Render web service), `https://...` |

Its own code reads `SENTRY_DSN` and `APP_RELEASE` (the commit) from the environment: set them on
the host to the project's DSN and the deployed commit.

**The traffic simulator** (the Start and Stop buttons on the bookstore's Overview) sends pretend
shoppers' requests, about one every 1.5 seconds for at most 10 minutes. It only ever talks to a
copy **on this Mac**, never to a deployed site, so it cannot send automated load to anyone's
real server. To use it, run the bookstore on the Mac with the project's DSN:

```bash
docker build -t bookstore-demo --build-arg APP_RELEASE=$(git -C ../bookstore-demo rev-parse HEAD) ../bookstore-demo
```

```bash
docker run --rm -p 127.0.0.1:8100:8000 -e SENTRY_DSN='<the DSN>' bookstore-demo
```

and start the backend with that project's number (the number in its dashboard address,
`/projects/<N>`):

```bash
make demo-backend FIX=1 PUBLISH=1 PROJECT=<N>
```

`PROJECT=<N>` also checks the Mac copy's `/health` for that project instead of its public
address. Afterwards stop the container (Ctrl-C) and quit Docker Desktop.

## The crash receiver (C2)

**What it is.** A Supabase Edge Function (a small program Supabase runs for you on the internet),
`supabase/functions/ingest`. It is the only part of the system the internet can reach. It:

- accepts only `POST .../ingest/api/<project id>/envelope/` (and `/store/`, for older SDKs);
- needs the project's key (in the DSN), compared in constant time; an unknown project and a wrong
  key get the same answer, so nobody can find out which projects exist;
- refuses more than 1 MB, both as sent and once unzipped (so a tiny "zip bomb" cannot grow);
- keeps only crash events (at most 50 items per report), and at most 60 a minute and 100 waiting
  per project (50 MB waiting in total); past that it answers "429, try again in 60 seconds",
  which the SDK respects; reports still waiting after 2 days are deleted;
- stores the report as sent. The strict conversion (keep variables only from your app's own code,
  size limits) happens on your Mac, with the same tested code as before.

**The DSN** (the address the Sentry SDK sends crashes to) looks like:

```
https://<project key>@<your project ref>.supabase.co/functions/v1/ingest/<project id>
```

The dashboard shows it, with a copy button, on each project's settings page. The SDK
turns it into `https://<ref>.supabase.co/functions/v1/ingest/api/<project id>/envelope/`.

### Deploying it

The deploy command is in the one-time setup above. `--no-verify-jwt` is needed because your
app's SDK sends its project key, not a Supabase sign-in token; the function checks that key
itself. The function reaches your database with the key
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
