# The live demo's dashboard

The dashboard is the web page where you connect your projects and watch them: whether each app is
up, which crashes came in, and what the AI did about each one. It lives in `dashboard/` (React, Vite and
TypeScript) and is meant to be put online with Vercel.

It never talks to your Mac. It reads from Supabase (the online database, see
[SUPABASE.md](SUPABASE.md)), and the backend on your Mac writes there. Buttons such as "Start
traffic" add a row to the `commands` table; the backend picks it up within a few seconds.

## What it shows

- **Projects** (the home page): one card per project with its status (Checking, Ready or Needs
  attention), its last health check and its open incidents, AI fixes used today against the
  daily cap of 10, and **New project** ([PROJECTS.md](PROJECTS.md)).
- **A project's Overview:** an uptime bar (one bar per health check, about the last 15 minutes),
  response times, open incidents, and, for the bookstore demo only, the traffic simulator's start
  and stop buttons.
- **Incidents:** one row per kind of crash (the same error in the same function), with its status.
- **An incident:** the crash (error, file and line, the local variables at the crash, the request
  that crashed), the live timeline of the fix job, the model's explanation (shown as its own,
  unchecked words), the patch, the model's crash check, the replay before and after the fix, the
  draft pull request link, and "Retry fix" for an incident that was not fixed.
- **Settings:** the project's settings, its DSN and setup lines with Copy buttons, Rotate key and
  Delete project.

New incidents and timeline steps appear by themselves (Supabase Realtime, a live connection).

## Who can see what

- **Signed out:** only the sign-in pages.
- **Signed in, not on the allow-list (or email not confirmed):** an "access pending" page.
- **Signed in and on the allow-list:** everything above.

The page only uses this to choose what to show. The real gate is in the database: its row-level
security returns no rows to anyone who is not allowed, even if they skip the page and call
Supabase directly.

## Running it on your Mac

Look at the pages with made-up data, no Supabase needed:

```bash
cd dashboard && npm ci && npm run dev:sample
```

Then open <http://localhost:5173>. The made-up data only exists in this development mode; a
production build leaves it out.

With your Supabase project: copy `dashboard/.env.example` to `dashboard/.env.local` and fill in
the two values from **Project Settings → API keys** (the **publishable** key, never the secret
one; the page refuses to start with a secret key). Then:

```bash
cd dashboard && npm run dev
```

## If sign-in does not work

- **"Sample data" is shown next to the name:** this is `npm run dev:sample`. Nothing there
  reaches Supabase, so GitHub, Google, sign-up and reset cannot work. Use `npm run dev`.
- **No confirmation email arrives:** Supabase's built-in email sender only delivers to the email
  addresses of your Supabase organization's members, and only a few emails an hour. To send to
  anyone else, set up your own email sender in **Authentication → Emails → SMTP Settings** (for
  example Resend or Postmark). Check the spam folder too. Signing up again with an email that
  already has an account sends nothing.
- **GitHub or Google sends you back with an error:** the redirect address (`http://localhost:5173/**`
  or the Vercel one) must be in Supabase's redirect URLs, and the provider's callback must be the
  Supabase callback URL (see SUPABASE.md).

## Putting it online with Vercel (your account; about 10 minutes)

1. Sign in at <https://vercel.com> with GitHub and click **Add New → Project**.
2. Import `Esteban-Gonzalez-Cer/trace-driven-repro`. Vercel asks for permission to read the
   repository: you may limit it to this one repository.
3. Set **Root Directory** to `dashboard`. Vercel then finds `vercel.json` there (Vite, `npm ci`,
   `npm run build`, the security headers).
4. Under **Environment Variables**, add the three public values:
   - `VITE_SUPABASE_URL`: `https://<project-ref>.supabase.co`
   - `VITE_SUPABASE_PUBLISHABLE_KEY`: `sb_publishable_…`
   - `VITE_GITHUB_APP_SLUG`: the GitHub App's short name ([PROJECTS.md](PROJECTS.md))

   Never add the secret key or the GitHub App's private key here: everything in these variables ends up in
   the public page. The build also stops if it finds anything that looks like a secret.
5. Click **Deploy**. When it finishes, note the address (`https://<name>.vercel.app`).
6. Back in Supabase, **Authentication → URL Configuration**: set the Site URL to that address
   and add `https://<name>.vercel.app/**` to the redirect URLs (see SUPABASE.md). Add the same
   address to the GitHub OAuth app's homepage and to the Google client's JavaScript origins.
7. Open the address, sign in with an allow-listed email, and check that the projects page loads. Then
   sign in with an email that is **not** on the list: you should see "Access pending".

Vercel also builds a preview for every branch; those addresses are not in Supabase's redirect
list, so sign-in on them sends you back to the main address. That is on purpose.

## Security in short

- The page holds only public values: the project address and the publishable key.
- `npm run build` scans the built files for secret keys, tokens and source maps and fails if it
  finds any (this also runs in CI).
- The page may only talk to itself and your Supabase project (a Content-Security-Policy: Vercel
  allows `*.supabase.co`, and the built page narrows it to your one project). It cannot be put
  inside another site's frame, and it loads no outside scripts, fonts or images.
- Every text from the backend or the model is shown as plain text, never as HTML. Pull-request
  links are shown only if they are `https://github.com/...`.
- Sign-in uses Supabase's PKCE flow, and every failed sign-in gets the same message, so the page
  never tells whether an email has an account.
- Packages are pinned exactly, and their install scripts do not run (`.npmrc`).
