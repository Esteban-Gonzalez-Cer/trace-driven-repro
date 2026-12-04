# Limitations

TODO: Phase 6. Must cover contamination, synthetic payloads, small N, oracle false negatives, Python-only scope, and Docker isolation limits.

## Recorded so far (to be expanded in Phase 6)

- **Synthetic payloads.** Crash reports are built from the maintainers' regression test, not taken
  from production. The traceback starts at the outermost library frame, because test frames are
  dropped to keep the oracle held out. A real report would also show application frames.
- **Crashes outside library code are out of scope** (Amendment 2). Bugs whose traceback never
  enters the library's own source are excluded at curation; this is a scope limit, not a model
  result.
- **Reduced oracles for mixed fixes** (Amendment 1). Where a fix bundles an unrelated change, only
  the crash part is graded. The write-up reports how many bugs this affects.
- **"Passes on the fix commit"** is checked as the buggy commit plus the gold source diff, which
  equals the fix commit except for test and documentation files (Amendment 3).
- **Results are written inside the sandbox** and could in principle be forged in-process by a
  malicious patch; see `SECURITY.md`.
- **Model access through Claude Code.** Calls go through the Claude CLI in script mode with tools
  off, not the bare API: the CLI adds its own small prompt overhead, temperature cannot be set,
  and its version is part of the setup (logged with every call). Results describe the model as
  served this way.
- **Environments that cannot be pinned.** Candidates whose test dependencies cannot be pinned
  reproducibly at the buggy commit are excluded (criterion 2), for example projects still on
  Poetry's old format; the screening log records each case.
- **Screening order.** Candidates whose fix descriptions mention an exception or a crash are
  screened first (DECISIONS.md), so the test set may lean toward bugs described that way.
- **Test suites that need gc access.** The sandbox blocks every gc walk (red-team round 3), so
  bugs whose test suite cannot run without a tool that patches builtins through gc (older
  starlette commits and `blockbuster`) cannot be used.
- **One model.** Only Claude Sonnet 5.5 is evaluated (the spec's minimum tier), so nothing can be
  said about other models; see DECISIONS.md for why a second vendor was set aside.
- **Contamination is only described.** Cohorts split at the model's stated training cutoff
  (June 2026): 16 pre-cutoff and 14 post-cutoff bugs. Small groups, no test; a stated cutoff is
  approximate.
- **Run interruptions.** The final run was spread over about 24 hours by plan limits and the
  usage guard; 88 unfinished trial attempts were set aside and rerun from scratch (DECISIONS.md,
  2026-11-13). A rerun trial is a fresh, independent trial, but the model service may have
  changed slightly between the first and last trials.
- **Oracle false negatives.** The maintainers' tests sometimes check a choice the crash report
  does not reveal (an exact message, a new rule). In the audit sample, 1 or 2 of 12 rejected
  patches were valid fixes (8% to 17%, wide intervals). "Correct" means the crash is fixed
  without breaking the baseline; a quarter of correct patches differ from the maintainers' fix
  in a way a reviewer would mention.
- **AI first-pass auditor.** The audit's first pass was done by an AI from the same vendor as
  the model under test; the project owner, not a maintainer of these libraries, reviewed a
  sample of 20 decisions (18 agree). State Deficit labels were only partly blinded.
- **Cohorts are confounded.** The post-cutoff cohort holds all six tomlkit bugs; library, bug
  age and difficulty cannot be separated, so the cohort difference is not evidence of
  contamination.
- **Low power.** With 30 bugs and 5 discordant pairs, a difference of 10 to 15 points between
  the pipelines would go undetected.
- **Crash reports differ between the two studies.** The M4 study used payload schema 1 (values
  cut at 160 characters, one report with no variables); the Phase 5b study uses schema 2
  (Amendment 6). Results of the two studies are not directly comparable on that account.
- **The second study's test set (test2).** 28 bugs, short of the 30 target, from 7 libraries
  (jinja2 and more-itertools 6 each, click 1); fixes go back to 2024-12 because the last 12
  months were used up, so 19 of 28 are before the model's stated training cutoff. Two bugs
  (starlette-3510, -3520) read as missing features; results are also shown without them. The
  audit found a third (starlette-3130, whose tests check a new `response.extensions` entry)
  after the run; it stays in the "without" view because that list was frozen.
- **The second study's audit is not blinded.** The first pass saw the results and which arm
  wrote each patch; the owner's second review of a sample is still to come.
- **Tuned on already-seen bugs.** B2's settings were chosen in three practice rounds on the 35
  bugs of the first study, one trial each; old B was not tuned again. The fresh set measures
  both arms fairly, but B2 had a design phase old B did not.
- **The live demo proves the plumbing, not accuracy.** Its six bugs were planted by us (with
  Claude's help) in our own app and are fixed by the same family of model, so a fixed demo bug
  says nothing about how often real bugs get fixed; Studies 1 and 2 measure that.
- **The live replay sends one request to a fresh app.** A crash that needed earlier requests (a
  cart filled before, a discount code applied before) does not happen again on its own, so the
  replay reports "did not crash the app on its own" instead of a fix. Of the six demo bugs, the
  catalog, search and orders crashes replay on their own; the cart, discount and checkout ones
  depend on earlier requests. Those fixes are checked only by the app's tests and the model's
  crash check.
- **Projects are Python web apps in the owner's own repositories.** A project must be a FastAPI,
  Starlette, Django or Flask-style app (ASGI or WSGI) with a fully pinned lock file that includes
  pytest, sentry-sdk and its server; organizations' repositories, forks and archived ones are
  refused. Other languages, monorepos with several apps, and apps that need a database or other
  services to start are not supported.
- **A crash needs the deployed commit.** The Mac rebuilds exactly the version that crashed, from
  the report's `release`; a report without a full commit SHA in the branch's history becomes an
  incident that is not fixed.
- **Draft PRs on private repositories need a paid GitHub plan.** GitHub Free allows draft pull
  requests only on public repositories, so on Free a private project's fix is made and tested
  but the pull request is refused.
- **The traffic simulator is for the bookstore copy on the Mac only.** Other projects get crashes
  only from their real users.
