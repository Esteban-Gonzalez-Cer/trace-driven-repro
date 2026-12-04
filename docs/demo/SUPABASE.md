# Supabase setup for the live demo

Supabase is the online database and sign-in service behind the live demo's dashboard. Think of it
as a hosted Postgres database (the same kind of database the harness already uses locally) that
also handles accounts and logins, and can push changes to web pages as they happen.

This guide is for the project owner. You do every step yourself in your browser; nobody else
(Claude included) should ever see your keys or passwords.

## What lives in Supabase

| Table            | What it holds                                                                      | Who writes it              |
| ---------------- | ---------------------------------------------------------------------------------- | -------------------------- |
| `incidents`      | One row per distinct crash of the bookstore app: error type, message, file, status | the backend on your Mac    |
| `incident_events`| The timeline of each incident (crash received, fix started, PR opened, …)          | the backend                |
| `fix_jobs`       | Each AI fix attempt: tokens used, diff, crash check, explanation, replay result    | the backend                |
| `uptime_checks`  | Is the bookstore app up? Status code and response time                             | the backend                |
| `commands`       | Dashboard buttons (`traffic_start`, `traffic_stop`, `retry_fix`)                   | allowed dashboard users    |
| `allowed_emails` | The guest list: emails that may see the dashboard data                             | you (SQL editor) only      |

Who can see what (the database enforces this itself with **row-level security**, rules attached to
each table that run on every read and write, so a bug in the dashboard cannot leak data):

- **Not signed in:** nothing at all.
- **Signed in, but email not on `allowed_emails`, or email not confirmed yet:** an empty dashboard.
- **Signed in, confirmed, on the list:** can read everything except the list itself, and can press
  the three buttons. Cannot change or delete anything.
- **The backend on your Mac** (with the secret key): reads and writes everything.

The rules and the tables are in `supabase/migrations/`; `supabase/tests/` checks every rule above.

## 1. Create the project

1. Sign in at <https://supabase.com/dashboard> and click **New project**.
2. Name it (for example `trace-driven-demo`), pick the region closest to you, and let Supabase
   generate a strong **database password**. Save it in your password manager. The demo code never
   needs it; only the "apply the schema" step below asks for it once.
3. Wait until the project is ready. Note the **project reference**: the short code in the project's
   address, `https://<project-ref>.supabase.co`. That address is your `SUPABASE_URL`.

## 2. Apply the schema (tables and rules)

From the repository folder on your Mac (`npx` runs the Supabase command-line tool without
installing it, like running a composer or npm script):

```bash
npx supabase login
```

```bash
npx supabase link --project-ref <project-ref>
```

```bash
npx supabase db push --remote --dry-run
```

```bash
npx supabase db push --remote
```

`login` opens your browser once. `link` asks for the database password from step 1 and remembers
the project (in `supabase/.temp/`, which git ignores). `db push --remote` creates the tables and
rules from `supabase/migrations/` in the linked online project; `--dry-run` first lists the
migration files it would apply, without changing anything. Run it again whenever a new migration
file appears in that folder.

Two things to watch:

- Without `--remote`, the tool targets the throwaway **local** copy in Docker instead and fails
  with `connection refused` on `127.0.0.1:54322` when that copy is not running.
- Run it from a checkout that has `supabase/migrations/` (the `main` branch once this guide's pull
  request is merged, then `git pull`). If the dry run lists no migration, you are in a checkout
  without them.

Then, in the Supabase dashboard:

- **Table Editor**: you should see the six tables, each marked as protected by RLS.
- **Project Settings → Data API**: only the `public` schema exposed. If there is an option to
  expose new tables automatically, turn it off (the migration grants every right explicitly).

## 3. Email sign-in, confirmation and password rules

In **Authentication → Sign In / Providers**:

1. **Email** provider: on.
2. **Confirm email**: on. Until someone clicks the link in the confirmation email, the database
   treats them as a stranger, even if their address is on the list.
3. **Allow anonymous sign-ins**: off.
4. **Secure password change**: on (asks for a recent login before a password change).

In **Authentication → Policies** (or **Passwords**, depending on the dashboard version):

- **Minimum password length**: 10 or more.
- **Password requirements**: lowercase, uppercase and digits (symbols too if you like).
- **Leaked password protection**: turn it on if your plan offers it.

Keep **Allow new users to sign up** on, so people on your list can create an account. Strangers
can sign up too, but they see an empty dashboard.

Supabase's built-in email sender is limited to a few emails an hour, which is fine for a demo. For
more, add your own SMTP server under **Authentication → Emails → SMTP settings**.

## 4. Redirect URLs

A **redirect URL** is where Supabase may send someone's browser back to after they sign in. Only
addresses on this list are accepted, which stops a fake site from receiving a login.

In **Authentication → URL Configuration**:

- **Site URL**: `http://localhost:5173` for now (the dashboard running on your Mac). When the
  dashboard is on Vercel, change it to `https://<your-dashboard>.vercel.app`.
- **Redirect URLs**: add
  - `http://localhost:5173/**`
  - `https://<your-dashboard>.vercel.app/**` (once you know the Vercel address)

Avoid a wildcard that matches every Vercel preview address of every project; list the exact
addresses you use.

## 5. GitHub sign-in

1. In Supabase, open **Authentication → Sign In / Providers → GitHub** and copy the **Callback URL**
   it shows. It looks like `https://<project-ref>.supabase.co/auth/v1/callback`.
2. On GitHub: **Settings → Developer settings → OAuth Apps → New OAuth App**.
   - Application name: `Trace-driven demo dashboard`
   - Homepage URL: `http://localhost:5173` (change it to the Vercel address later)
   - Authorization callback URL: the callback URL from step 1
3. Click **Register application**, then **Generate a new client secret**.
4. Back in Supabase's GitHub panel: turn it on, paste the **Client ID** and the **Client secret**,
   and save. The client secret goes into Supabase only; you can close the GitHub page afterwards
   (GitHub never shows the secret again; generate a new one if you need it).

The email Supabase records for a GitHub user is that account's verified primary email. Supabase
only marks it confirmed when GitHub says it is verified, so an unverified address on GitHub does
not get through the allow-list.

## 6. Google sign-in

1. Go to <https://console.cloud.google.com>, create a project (for example `trace-driven-demo`).
2. Open **Google Auth Platform** (called **OAuth consent screen** in older versions):
   - App name, your support email, audience **External**.
   - Data access (scopes): `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`. Nothing
     else.
   - While the app is in **Testing**, add each person who should sign in as a **test user**.
3. **Clients → Create client → Web application**:
   - Authorized JavaScript origins: `http://localhost:5173` and, later,
     `https://<your-dashboard>.vercel.app`
   - Authorized redirect URIs: the Supabase callback URL
     (`https://<project-ref>.supabase.co/auth/v1/callback`, shown in Supabase's Google panel)
4. Copy the **Client ID** and **Client secret** into **Authentication → Sign In / Providers →
   Google** in Supabase, turn it on, save.

## 7. Put your email on the guest list

In the Supabase dashboard, **SQL Editor → New query**:

```sql
insert into public.allowed_emails (email, note) values ('you@example.com', 'owner');
```

Replace `you@example.com` with the email you sign in with. Capital letters and spaces are cleaned
up automatically. To remove someone:

```sql
delete from public.allowed_emails where email = 'friend@example.com';
```

Only the SQL editor (or the backend's secret key) can change this list; the dashboard cannot even
read it.

## 8. Which key goes where

Open **Project Settings → API Keys**. There are two kinds of key:

| Key                                  | Public?                 | Where it goes                                                                                         |
| ------------------------------------ | ----------------------- | ----------------------------------------------------------------------------------------------------- |
| **Publishable key** (`sb_publishable_…`) | Yes, safe in a web page | The dashboard's settings (local `.env.local` and Vercel's environment variables), with the project URL. It only identifies the project; the rules above decide what each signed-in person sees. |
| **Secret key** (`sb_secret_…`)        | **No, never**           | Only the `.env` file at the root of this repository on your Mac.                                      |

The Mac's `.env` gets these two lines (the file is ignored by git):

```
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_SECRET_KEY=<your secret key>
```

The secret key skips every rule in the database, so:

- never put it in the dashboard code, in Vercel, in a commit, in a chat or in a screenshot;
- if you think it leaked, create a new secret key on the API Keys page, update `.env`, and delete
  the old key;
- do not use the older `anon` and `service_role` keys; if the API Keys page lets you, disable them.

## 9. Realtime

Realtime is what makes new incidents and timeline steps appear on the dashboard without a page
refresh. The migration already turns it on for `incidents` and `incident_events`, and Supabase
checks the same read rules before sending a change to a browser, so strangers receive nothing.

If **Realtime → Settings** offers **Allow public access** for channels, turn it off: only
signed-in users then open channels at all.

## 10. Check it works

1. Sign up with an email that is **not** on the list, confirm it, sign in: the dashboard is empty.
2. Sign up with your listed email but do not click the confirmation link yet: you cannot sign in
   (or, if you can, you see nothing).
3. Confirm the email and sign in: you see the data and the buttons work.

## Running the rule tests on your Mac

The rules are tested against a throwaway local copy of Supabase in Docker:

```bash
npx supabase start
```

```bash
npx supabase test db
```

```bash
npx supabase stop --no-backup
```

`start` downloads the Supabase containers the first time (a few GB) and applies the migrations;
`test db` runs `supabase/tests/*.sql`; `stop --no-backup` shuts it down and deletes the throwaway
data. It only touches containers named after this project (`trace-driven-repro`).
