# Decisions

Choices left open by the spec, or packaging details that do not change it. Spec changes go in
[`AMENDMENTS.md`](AMENDMENTS.md) instead.

## 2026-11-01: Python versions

- **Harness:** Python 3.12 (`.python-version`, `requires-python >=3.12`, CI on 3.12), managed
  by uv with a committed `uv.lock`.
- **Bug environments:** each bug pins one exact Python version in its manifest
  (`python_version`), 3.11 by default (`python:3.11-slim`, spec §5.2). The harness never runs
  bug code in its own interpreter.

## 2026-11-01: Package namespace

Spec §11 lists `src/dataset/`, `src/agent/`, and so on. These live under a single package,
`src/tracerepro/<module>/`, so they cannot clash with top-level names such as `dataset`. The
module layout is unchanged.

## 2026-11-01: Spec tag name

The frozen spec is tagged `spec-v1.0` rather than `v1.0`, so harness release tags (`v0.x`,
`v1.x`) can never collide with it.

## 2026-11-01: Repository visibility

Public from day one, at `github.com/Esteban-Gonzalez-Cer/trace-driven-repro`.

## 2026-11-10: Context cap in characters, imports ranked by use

- The context cap (plan §6.2) is measured in **characters**, not tokens, so a second model would
  get byte-identical context whatever its tokenizer. Token counts are logged per call. The cap
  started at 120,000 characters and was raised to 250,000 on 2026-11-11 (see below).
- Imported files are ordered, and dropped over budget, by how often the trace files use the
  names they import from each file. An alphabetical order was tried first; on marshmallow-3082
  it dropped `fields.py`, the file the maintainers fixed, for no principled reason. Use counts
  come from the buggy code only and never look at the fix. Decided on the dev set, before any
  test-set bug is screened. Full rule in `METHODOLOGY.md`.
## 2026-11-10: Models and how they are reached (spec §16)

- **Main model:** Claude Sonnet 5.5 (`claude-sonnet-5-5`). Claude Haiku 5.5 (`claude-haiku-5-5`)
  is used only while testing the plumbing. Claude only for now; the client takes one provider
  per vendor, so a second vendor can be added later (spec §15 lists two models as frozen; until
  then the minimum tier, one model, applies).
- **Access through the Claude plan, not the paid API.** Every call goes through the `claude`
  CLI in script mode (`claude -p`), locked down to a plain text-in, text-out model (no tools,
  empty working folder, our own system prompt). No API key is used and no API money is spent.
  What is measured is therefore "the model as served by Claude Code in script mode, tools off";
  the CLI version is logged with every call (`LIMITATIONS.md`).
- **Settings recorded per run:** model id, effort and CLI version. There is no temperature:
  current Claude models accept only their default sampling settings, and the CLI does not
  expose it.
- **Output limit:** set through `CLAUDE_CODE_MAX_OUTPUT_TOKENS`. Checked with CLI 2.1.308: when
  an answer outgrows it, the CLI asks the model to continue up to four turns, then reports an
  error and drops the partial text. The harness counts that, and any reply that needed more
  than one turn, as output cut off (`max_tokens`): a failed attempt, never an infrastructure
  error. The real limit is therefore up to four times the setting; the default (16,000) is far
  above any patch the size limits allow.
- **Overhead:** the CLI adds about 590 prompt tokens of its own to every call (measured with
  `make llm-smoke`); they are counted in the logged usage and the per-run token cap.
- **Spending:** none on the API. Plan usage is limited by the usage guard (calls per hour and
  per day, a pause between calls) and by the per-run token cap.

## 2026-11-11: Feedback after any failed attempt; which patch is submitted

- The plan (§6.4) describes feedback when tests regress. A reply can also fail earlier: cut off,
  unreadable, rejected by the validator, or not applying. Each of these costs one attempt and is
  also followed by feedback saying what went wrong, so no attempt is wasted silently. The same
  rule holds for both pipelines.
- The submitted patch is the last one that ran clean on the visible tests, else the last one
  that applied. A patch that broke visible tests is still submitted when nothing better exists:
  the evaluator, not the agent, decides whether it is correct.

## 2026-11-11: Context cap raised to 250,000 characters; prompts v2

Found on the first dev run (PR #38): at 120,000 characters marshmallow-3082's fix lay in a file
shown only as an outline, and the model declined to guess. Decided with the project owner, on
the dev set, before any test-set bug is screened:

- **Cap: 250,000 characters** (about 60,000 tokens). Measured on the dev bugs: three fit whole
  (marshmallow-3004, -3016, -3082); flask-6096 keeps its trace file whole and outlines its
  imports; more-itertools-1342 keeps its 5,654-line trace file whole and drops its one import.
  The context covers the crash fix for all five (at 120,000: four of five).
- **Cost:** up to about twice the input tokens per call. Spec §9 estimated 10k to 30k tokens of
  context per call; that was an estimate, not a frozen value. The per-run token cap is raised
  provisionally from 150,000 to 300,000 to match, until step 6 measures real runs.
- **Prompts v2:** the system prompt now says that no more files will ever be shown, that some
  files may be shown only in part, and that the model should reason from what it has and still
  give its best answer; the retry prompt repeats it. v1 is kept for the earlier run's records.
- A readable reply with no fix in it is recorded as `declined`, not as a malformed reply.
- Fault Localization Miss is now checked line by line (Amendment 5).
- Not chosen: letting the model ask for more files. Spec §6 gives the agent static context with
  no repository search; that would change the research question and need an amendment that
  "it would be nicer" does not justify.

## 2026-11-11: Pipeline A details

- **Gate target from the payload:** the exception type (module-qualified as the harness plugin
  names it) and the innermost in-app frame of the payload. It equals the manifest's
  `target_exception` and `target_frame` by construction (Amendment 2), but the agent stage never
  reads the manifest's oracle fields.
- **Same rule as preflight:** the gate calls `dataset.preflight.crash_target`, so a failure
  raised in the test itself, or with no library frame, never counts as a repro.
- **One conversation:** the patch request follows the repro exchange in the same conversation,
  sending only the repro test and its failure (the context is already in the first turn).
- **The repro must pass after the patch.** A patch that applies with no regression but leaves
  the repro failing is a failed attempt (`repro_still_fails`); it can still be submitted if
  nothing better exists, and the evaluator decides.
- **Run status without a valid repro:** `no_repro` when the last test passed on the buggy code,
  `invalid_repro` otherwise; each attempt keeps its own label for the taxonomy.

## 2026-11-11: Measured usage; per-run token cap and pacing (plan §6.6)

Both pipelines on the 5 dev bugs with Claude Sonnet 5.5, cache off, one trial, no cap in the
way (run `measure-e90962f5-v2-claude-sonnet-5-5-cli2.1.308`). Tokens count every input, output
and cached token of every call; dollars are the CLI's list-price estimate (nothing is spent on
the plan).

| bug | A tokens | A calls | B tokens | B calls |
|---|---|---|---|---|
| flask-6096 | 137,679 | 2 | 68,360 | 1 |
| marshmallow-3004 | 146,796 | 2 | 73,097 | 1 |
| marshmallow-3016 | 30,577 | 2 | 15,245 | 1 |
| marshmallow-3082 | 143,293 | 2 | 71,451 | 1 |
| more-itertools-1342 | 269,425 | 3 | 88,891 | 1 |
| **mean** | **145,554** (about $0.59) | 2.2 | **63,408** (about $0.26) | 1.0 |

Agent time per run: about 23 s (A) and 14 s (B); grading takes longer than the agent.

- **Per-run token cap: 400,000**, shared by both pipelines (spec §6 budget matching). Each call
  re-sends the whole conversation, so a run costs about one context per call; Pipeline A's worst
  case (2 repro and 2 patch calls) on the largest dev context is about 360,000. The cap never
  cut a measured run short; it exists to stop a runaway one.
- **Pacing** stays at 60 calls per hour, 400 per day, 2 s between calls. One model's full
  experiment (30 bugs, 3 trials, 2 pipelines) is about 90 runs per pipeline, roughly 290 calls
  and 19 million tokens (about $77 at list price): a day or two of plan usage.
- **Spending limit:** none in money, since the plan is used. The guard and the cap are the
  limits.

## 2026-11-11: Safety refusals are model refusals

When the model's safety classifier declines a request, the CLI reports an error ("safeguards
flagged this message") instead of a `refusal` stop reason. It is classified as a refusal: a
failed attempt, never retried, never an infrastructure failure (which would make the runner set
the trial aside and rerun it indefinitely). Found by the prompt-injection round.

## 2026-11-11: One model (Claude); Codex tested and set aside

Decided by the project owner. The study uses one model, Claude Sonnet 5.5 through the Claude
plan (the spec's minimum tier, §2). A second vendor was considered only if it could also run on
a subscription plan, so OpenAI's Codex CLI (0.167.0-alpha, bundled with the ChatGPT app, signed
in with the owner's ChatGPT account) was tested with six small calls from an empty folder:

- It runs in script mode (`codex exec --json`), reports token usage, and the model can be chosen.
- With its defaults, asked to, it read a decoy file in its folder (the secret came back in the
  reply), ran `ls`, and browsed a web page, all in its "read-only" sandbox.
- The shell and web search can be switched off; image viewing, patch writing, image generation,
  helper agents and a code runner cannot. Its built-in instructions (about 13,800 tokens per
  call) cannot be replaced (`base_instructions` is ignored), only added to.

Containment would be weaker than for Claude (tools would run before a reply could be refused),
and the comparison would mix the model with Codex's own agent instructions. Revisit if a later
release can switch off every tool and replace its instructions, or with an API key.

## 2026-11-11: Bugs in scope, and their kind

Decided by the project owner: what matters is a bug that surfaces as an exception with a stack
trace, whether or not the application keeps running. A backend exception that is caught and
logged still leaves a traceback (exactly what an error tracker captures) and can still break a
feature, such as logging in.

- **In scope:** every bug whose regression test fails with an uncaught exception from library
  code, as selection criterion 1 already says. This keeps marshmallow-3016 and -3082, whose
  library raises its own `ValidationError` for valid input. No amendment is needed.
- **Out of scope:** bugs with no exception at all (silently wrong output): there is no trace for
  the agent to start from.
- **Kind, recorded per bug** (`crash_kind` in the manifest, set by preflight from the innermost
  frame of the oracle failure): `library_raise` when that frame is in the library and its line
  is a `raise` statement (the library rejected something on purpose); `python_failure`
  otherwise (Python or the standard library failed inside a library call). Dev set: flask-6096,
  marshmallow-3004, more-itertools-1342 are `python_failure`; marshmallow-3016 and -3082 are
  `library_raise`.
- **Reporting:** results are also given per kind, descriptively (the groups are small).
- **Test-set balance:** at most 6 test bugs per library, so that no library dominates (3 of the
  5 dev bugs are marshmallow).

## 2026-11-11: Screening order by crash words

Candidate pull requests are found mechanically (`find_candidates`), and those whose title or
description mentions an exception, a traceback or a crash are screened first. Mechanical
screening of every merged pull request would mostly test feature work: the first 25 candidates
had a 20% yield even when picked by hand, and each failing candidate costs an image build. The
order changes which candidates are screened first, never whether a screened candidate passes,
and every screened candidate is logged. Possible effect, noted for LIMITATIONS.md: the test set
leans toward bugs whose fixes were described as crashes.

## 2026-11-11: Environment fixes found in the first screening batch

Tooling fixes, applied to every candidate; none changes a selection criterion or a check.
Candidates that failed only because of them were screened again.

- **Real version instead of `0.0.0`.** Images install the project with the version of the newest
  release tag reachable from `c_bug` (`repo.tag_version`; `0.0.0` only if there is none). With
  `0.0.0`, `pip check` failed when a test dependency needs a minimum version of the project
  itself (attrs-1571: hypothesis needs attrs>=22.2).
- **Commits older than the project's `uv.lock`.** The `uv-lock` profile then resolves the same
  test dependencies from how the project declared them at that commit (`candidate.
  _fallback_inputs`): dependency groups, else optional-dependency extras of the same name,
  else a test requirements file, always capped at the fix date. Poetry-era projects (rich
  before its move to `[project]`) cannot be resolved this way and stay Criterion 2 exclusions.
- **Dev configs list the dev bugs explicitly**, and a run refuses any manifest outside its
  config's `split` (`RunConfig.split`, default `dev`). Before this, the dev configs selected
  every manifest and would have run the model on test bugs once they existed.

## 2026-11-11: Screening batch 2 fixes

- **Optional test tooling the sandbox forbids is left out of the environment.** Starlette's
  conftest activates `blockbuster` (it flags blocking calls in async code) for every test;
  `blockbuster` patches builtins through `forbiddenfruit`, which calls `gc.get_referents`. The
  sandbox blocks every gc walk (red-team round 3), so every starlette test errored at setup and
  real crashes were excluded as "not a crash". The gc block stays; instead the starlette profile
  drops `blockbuster` and `forbiddenfruit` from the lock (`deps.drop`), a set-up the project
  supports (its conftest skips the fixture when `blockbuster` is missing). The affected
  candidates were screened again; two pass. Older starlette commits import `blockbuster`
  unconditionally in their conftest: without it the suite does not load, and with it every test
  errors at the gc block. Those candidates (starlette-3271, starlette-3545) cannot be used; the
  screening log records them as `preflight_fail` with the import error.
- **Bug kind, refined.** `library_raise` now also needs the raised class to be what the `raise`
  statement creates: an error while building the exception (starlette-3783:
  `raise ValueError(f"... {cast.__name__}")` fails with `AttributeError`) is a
  `python_failure`. A bare `raise` or `raise exc` still counts as deliberate.

## 2026-11-11: pytest's unraisable-exception plugin is switched off

Found by the CI known-answer job after batch 2: with an empty patch, click-3739's oracle tests
crash and leave temporary files open (the bug itself). Python closes them later, at a random
moment, and pytest's unraisable-exception plugin turned the resulting `ResourceWarning` into a
failure of whatever test was running then (click treats warnings as errors). An unrelated
baseline test (`test_basic_defaults[42-type1-42-int]`) failed in the grader's run, where the
oracle tests run first, but never in preflight's stability runs, where they run last.

Every pytest run of the harness (preflight, the agent's workbench, the grader, the plain
re-check, the repro oracle) now passes `-p no:unraisableexception`, so a warning fired during
garbage collection cannot fail an unrelated test. A harness bug fix (spec §15 (a)): verdicts of
a correct patch never depended on it, but labels (Regression Failure) and the agent's feedback
could. All 12 real bugs were re-run through preflight with the new command.

## 2026-11-11: Test set complete (30 bugs)

Screening stopped by the stop rule at 30 test bugs, after 208 candidates in all (35 passed
preflight: 5 dev and 30 test; 170 excluded; 3 preflight failures), every decision in the
screening log. The last rounds also looked at fixes merged up to two years back
(`--since 2024-11-11`), once the most crash-like candidates of the last 12 months were used up;
criterion 5 prefers recent fixes but does not require them. Fix dates in the test set run from
2025-08 to 2026-11. Kinds: 18 `python_failure`, 12 `library_raise` (after the kind rule
correction below). Per library: marshmallow,
more-itertools and tomlkit 6 each (the cap), starlette 4, click 3, werkzeug 2, requests,
flask and attrs 1 each.

## 2026-11-11: Subtest counting differs between pytest versions

Found by the per-bug known-answer job: with an empty patch, more-itertools-1182 was scored
`tampered`. Its oracle test has 4 failed subtests; pytest 9.1 (pinned by that bug) counts the
test itself as passed in the console summary, pytest 9.2 as failed, and the three-way check
assumed 9.2. The check now accepts either count for exactly those tests (`summary_mismatch`):
the console may show up to that many more "passed" and as many fewer "failed", nothing else.
The leeway only lets the console show more passes than the results file, never fewer, and the
per-test JUnit comparison is unchanged, so it cannot help a forged pass. A harness bug fix
(spec §15 (a)).

## 2026-11-11: Dress rehearsal (plan §7.3)

The final run's exact settings (`benchmark/configs/dry-run.yaml`: Sonnet 5.5, both pipelines,
3 trials, cache off, 400k cap) on the 5 dev bugs, run `dry-run-94b6a4a1-v2-claude-sonnet-5-5-
cli2.1.308`. Tuning only, never reported as results.

- 30 trials, 26 correct. Pipeline A: 5/5 bugs solved by the 2-of-3 rule (12/15 trials; repro
  oracle 13 valid, 1 invalid); Pipeline B: 5/5 (14/15). Tokens per run: A mean 144k (max 270k),
  B mean 64k (max 89k), all under the cap. 48 model calls.
- Checked on every trial folder: complete (`record.json`, `verdict.json`, `calls.jsonl`), a
  label on every failure, no oracle test id in any request, no cache hit, no prompt leak, no
  key, email or username in the logs.
- **Resuming:** a second run of the same command skipped all 30 finished trials. A run stopped
  hard in the middle of a trial (a separate small Haiku run) left only its call log; the next
  run set it aside (`trial_n.aborted-*`) and redid it. The same run then hit the usage guard (60
  calls in the hour), paused cleanly (exit code 3) and set the unstarted trial aside.
- **Fix:** a run killed while a sandbox container runs could leave that container behind. Sandbox
  containers now carry the label `org.tracerepro.sandbox`, and every real run first removes
  leftover labelled containers (never any other container) and stale agent workbenches.
- **For the final run:** about 290 model calls; with the guard at 60 calls per hour it takes
  roughly 5 to 6 hours, pausing and resuming on its own terms if the plan limit is reached.

## 2026-11-11: Bug kind rule, corrected before the freeze

The batch-2 refinement (a `raise` counts as deliberate only if the name it calls is the raised
class) misread libraries that build their error in a helper: marshmallow's
`raise self.make_error("required")` and tomlkit's `raise self.parse_error(...)` were labelled
`python_failure`. Only a class-like (capitalised) name is now compared with the raised class,
so `raise ValueError(f"... {x.__name__}")` failing with `AttributeError` is still a
`python_failure`, and helpers count as deliberate. Re-checked on every manifest: 5 change to
`library_raise` (marshmallow-2994, tomlkit-565, -581, -663, -701), regenerated by preflight
with nothing else changed.

## 2026-11-11: Analysis plan and freeze (M3)

`docs/ANALYSIS_PLAN.md` fixes the analysis before the final run; its statistics are
implemented and tested (`tracerepro.analysis.stats`). The contamination cutoff for Claude
Sonnet 5.5 is Anthropic's stated training data cutoff, June 2026 (models overview page, read
2026-11-11; the reliable knowledge cutoff is also June 2026). `benchmark/configs/final.yaml` is
the frozen run config. The `m3-freeze` tag marks the commit; after it, only harness bug fixes
(with an amendment when the spec changes).

## 2026-11-13: Final run (Phase 4) and the session-limit message

The final run (`final-935ffcd2-v2-claude-sonnet-5-5-cli2.1.308`) finished all 180 trials over
44 invocations of the runner (2026-11-12 to 2026-11-13), at the `m3-freeze` commit with a clean
tree. 88 trial attempts were set aside (`trial_n.aborted-*`) and rerun from scratch: 42 at a
usage-guard pause (22 hourly, 20 daily) and 46 at the plan's 5-hour "session limit". No
finished trial was rerun, so none of this touches a result.

The session-limit message ("You've hit your session limit · resets 7:20pm") did not match the
provider's limit pattern, so it was read as an ordinary rate limit: retried 4 times, then an
infrastructure failure. Fixed after the run (P5.1): the pattern now also covers "hit your …
limit", "session limit" and "weekly limit", which stop the run cleanly like the other plan
limits. Each rejected retry was also written to the usage guard's ledger; once, the 140 entries
from these rejections (28 trials × 5 tries, no tokens used) were removed by hand from
`work/llm-usage.json` so the daily cap counted only real calls (a backup was kept). The caps
themselves never changed.

## 2026-11-15: Pipeline A retired; Pipeline B2 to be measured on fresh bugs

The M4 study found no reliable difference between the pipelines (A 21/30, B 24/30 bugs; exact
McNemar p = 0.375) while A used about twice the tokens and failed mostly at its strict repro
gate (17 of 25 failures). The project owner decided to keep only Pipeline B and improve it.

- **Pipeline A is retired** from main: its runner, prompts and tests are removed, and configs
  that use it (`final.yaml`, `dry-run.yaml`, `measure-sonnet.yaml`, records of runs at the
  `m3-freeze` tag) are refused with a pointer to that tag. The study, its committed results and
  `make analyze` are unchanged. The repro gate stays: Pipeline B2 reuses it as a soft check.
- **Pipeline B2** (plan Phase 5b): a crash check that never blocks a patch, fix rules from the
  owner's second review, escalation on retry, harness-mediated file requests, and richer crash
  reports. Old B stays runnable from the same code (B2's switches off, prompts v2).
- **Fair measurement:** the 35 bugs already used become the practice set; B and B2 are compared
  on a fresh, frozen set of bugs that no model has seen, under a new analysis plan written
  before that run.

## 2026-11-16: Pipeline B2 settings, chosen on the practice set

Three tuning rounds (the fixed maximum), one trial per practice bug (35), Sonnet 5.5 at medium
effort, crash check and file requests on. None of these runs is a reported result.

| Round | Change | Bugs fixed | Tokens |
|---|---|---|---|
| 1 (`practice-b2-r1`) | retries at Sonnet high effort | 28/35 | 2.30M |
| 2 (`practice-b2-r2`) | retries with Opus 5.5 (first attempts reused from the cache) | 28/35 | 2.29M |
| 3 (`practice-b2-r3`) | round 1 plus the file-request fixes below | 24/35 | 2.67M |

- **Escalation: Sonnet at high effort on retries.** Only 4 of 35 trials retried; Opus wrote
  different patches but no outcome changed, at about twice the cost-equivalent for those calls.
  One model is also simpler to describe. Opus on retries is not used.
- **File requests: kept, with fixes.** In rounds 1 and 2 the model never asked for a file, even
  when it wrote that it could not see the code its fix relied on (tomlkit-701), and a reply
  with no fix was told "no more files can be shown" while its one request was unused (a harness
  bug, flask-5797). `request_v3` now says to ask rather than guess, and that feedback reminds
  the model of an unused request. In round 3 the request was used once (flask-5797: 3 files
  granted, still no fix).
- **Round 3's lower count is run-to-run variation, not the change.** None of the 6 bugs whose
  outcome flipped asked for files or mentioned them; 3 of the 5 that got worse (attrs-1529,
  marshmallow-2994, more-itertools-1118) already gave mixed results over old B's 3 trials in M4.
  One trial per bug cannot separate a difference of 4 bugs from noise, which is why the
  decision rests on the fresh set and 3 trials per bug.
- **Frozen for the fresh-set run (B2 arm):** Sonnet 5.5, effort medium, prompts v3 as in
  practice round 3, `crash_check: true`, `file_requests: true`, `retry_effort: high`, at most 2
  patch attempts. Old B arm: same harness, switches off, prompts v2. Both arms use schema 2
  crash reports.
- **Seen but not tuned for:** the fix rules do not reliably stop symptom fixes. In round 3
  marshmallow-2901 kept `required=True` but now skips the constant's default when it is set, a
  special case that fails the maintainers' `test_constant_with_required`. The fix-quality
  measures in the analysis plan are there to show this, not to hide it.

## 2026-11-16: The fresh test set (test2), 28 bugs, and the freeze of the second study

- **Screening.** The same frozen criteria, preflight and per-library cap of 6 as Phase 3, on
  candidates never screened before, marked `split: test2`. 231 candidates written in 4
  batches (51, 45, 85 and 50) and 221 screened (in batch 4, 10 belonged to libraries already
  at the cap): 28 passed, every decision in the screening log. Candidates within a batch
  were screened round-robin across libraries, in each library's crash-word order, so the stop
  rule could not favour the library that came first.
- **Fix dates.** Batches 1 and 2 used fixes from the last 12 months; that pool was used up
  (werkzeug and more-itertools had none left), so batches 3 and 4 looked back to 2024-11-16,
  as Phase 3 did. Criterion 5 prefers recent fixes but does not require them. 19 of the 28 bugs
  are from before the model's stated training cutoff (2026-06-30), so contamination is more
  likely than in M4 (16 of 30); it affects both arms alike.
- **Stopping.** After batch 3 (23 bugs), one more batch was set as the last before its results
  were seen: screening would end at 30 bugs or after batch 4, whichever came first. It ended
  after batch 4 with 28.
- **Per library:** jinja2 and more-itertools 6 each (the cap), starlette 5, marshmallow and
  werkzeug 4, tomlkit 2, click 1. The set leans toward fewer libraries than M4's.
- **Feature-like bugs kept.** starlette-3510 and starlette-3520 crash because the library
  rejects a keyword argument the fix adds: they pass every frozen criterion but read as
  missing features. Removing bugs by hand after seeing them is what the frozen criteria rule
  out, so they stay; the analysis plan defines them by that message and shows the primary
  numbers without them as well, descriptively.
- **The run.** Both arms in one harness version; the arms alternate bug by bug
  (`scripts/final-b2.sh`, `experiment --bug`) because two runs cannot share Docker at once:
  each clears the other's sandboxes when it starts.
- **Freeze.** `docs/ANALYSIS_PLAN_B2.md`, the configs `final-b2-arm-b.yaml` and
  `final-b2-arm-b2.yaml`, and the analysis code are committed and tagged `m5b-freeze` before
  any model sees a test2 bug. By the owner's decision (2026-11-16) steps 6 to 8 of Phase 5b go
  in one pull request, because the owner is away and merges would hold up the run; the tag
  marks the freeze point inside that pull request.

## 2026-11-16: Phase 5c, two changes to B2 from the second study's failed trials

The owner asked how to turn the three bugs B2 solved in only 1 of 3 trials (jinja2-1702,
jinja2-1852, tomlkit-698) into 2 of 3. The logs of their failed trials show two harness gaps
and one model limit:

- **A requested file was sent again as the outline already shown.** On both jinja2 bugs every
  trial asked for `compiler.py`. Its whole text is larger than the 80,000-character request
  allowance, so it came back as an outline, the same one the context already held (the context
  was at 225,000 to 229,000 of 250,000 characters). The model then edited code it could not
  see: two trials failed with edits whose text is not in the file, and one made no change at
  all.
- **A crash check that did not reproduce left a clean patch untested.** The check did not
  reproduce in 15 of 84 B2 trials, on 6 bugs. In 9 of them, on 5 bugs, a patch that ran clean
  was then submitted with no test of the crash, among them 4 of the 6 jinja2 trials above.
- **tomlkit-698** found the right place in every trial, and every patch passed its own check.
  One narrowed the fix and one broke a test that exists only in the maintainers' fix commit,
  so nothing at agent time could see it. No general change addresses this without looking at
  the oracle; it is left alone.

Changes (prompts v4, two switches, both off by default so the second study reproduces
unchanged; `benchmark/configs/b2-v4.yaml`):

1. **Definition requests** (`request_definitions`). A request may name `path::function`,
   `path::ClassName` or `path::ClassName.method`, shown whole with the enclosing class
   headers; at most 3 files and 10 names. Paths are checked exactly as before. A large file
   whose outline is already shown is refused with a pointer to definition requests, and a
   round that showed nothing new does not use up the request (at most 2 rounds).
2. **One crash-check repair** (`check_repair`). When a patch runs clean but its check did not
   reproduce the crash, and an attempt remains, the model is shown what the check did and asked
   once for a corrected check (no edits). If the new check reproduces, the patch is run with it;
   if it still fails, the patch goes back as in B2.

Considered and not done:

- **Running the library's existing tests before submitting.** Already done since Phase 4: the
  workbench runs every patch against the visible baseline. The regressions in the second study
  were in tests added by the fix commit, which are not visible by design.
- **Several patches per trial, keep the best.** Triples the cost, and the only signal to choose
  by (the model's own check) passed for every tomlkit-698 patch, good and bad.

**No measured gain is claimed.** test2 was spent by the second study, and no fresh set is left
(screening for test2 already reached back to 2024-11). The changes were checked on the three
bugs above as a development run (`b2-v4`, commit 69fcbf1, 3 trials each, 2026-11-17).

**Development check: no sign of help.** 1 of 9 trials correct, against 3 of 9 for B2 on the
same bugs in the second study (descriptive; 3 trials per bug cannot tell the two apart).

- **Definition requests worked as built.** Every jinja2 trial asked for named methods of
  `compiler.py` and got them, in one round. But on jinja2-1702 all three looked in the
  compiler, while the bug is in `runtime.py`, which B2's one correct trial had asked for whole.
  On jinja2-1852, two trials still wrote edits for lines that are not in the file, after
  seeing the methods.
- **The check repair never helped.** It ran in 4 trials; no corrected check reproduced the
  crash (3 still passed on the buggy code, 1 reply sent no check).
- **tomlkit-698** lost all three trials to the test that exists only in the fix commit; neither
  change was involved (each check reproduced and passed).
- **Cost.** The six jinja2 trials used 276,000 tokens on average (271,000 to 281,000),
  against 206,000 for B2 on the same bugs in the second study (90,000 to 286,000).

**Decision (owner, 2026-11-17): not adopted.** The Phase 6 demo uses B2 as measured in the
second study (`final-b2-arm-b2.yaml`), the only version with numbers behind it. The code and
prompts v4 stay in the repository with both switches off, so the check can be repeated.

## 2026-11-27: Phase 6, the live demo's webhook receiver

The demo shows Pipeline B2 on one crash as it would arrive from Sentry: a webhook in, a draft
pull request out on the owner's fork of werkzeug (spec §10, plan §8.3). The receiver is the
first part of the harness that takes input from outside, so it is built to refuse first:

- **Local only.** It listens on 127.0.0.1 and refuses any other client. No tunnel or public
  address is part of the demo.
- **Signed, small and well-formed.** The body must carry an HMAC-SHA256 signature made with a
  secret from `.env`, as Sentry signs its webhooks; it is cut off at 256 KB while still being
  read; and it must pass a strict shape check (`live/payload_check.py`): exactly the payload
  format the builder writes, every string and list capped, no control characters, in-app
  frames naming library source files only. Every one of the 63 benchmark payloads passes it.
- **Only listed bugs, only prebuilt images.** A `tracerepro_bug` tag must name a bug in
  `benchmark/configs/live-demo.yaml` (werkzeug-3110, the owner's choice), and its image must
  already exist: a webhook never clones or builds anything. The tag is removed before the run,
  so the model sees the payload the benchmark measured.
- **One job at a time, three per server.** The Claude plan is spent only on purpose.
- **B2 as measured, no grading.** A job is the benchmark's agent stage (`run_trial`) with the
  received payload; `live-demo.yaml` must keep the measured arm's settings (a test checks it).
  A live crash has no maintainers' test, so the evaluator is never called.
- **Secrets never enter the environment.** `.env` is read into the objects that use the values,
  not into `os.environ`, so no child process (the Claude CLI, Docker, git) can inherit them.

FastAPI and uvicorn come in as a `live` dependency group, as the spec names them. The publisher
(the GitHub token, the fork checks) is the next step.

## 2026-11-27: Phase 6, the draft-PR publisher

A patch from the live demo becomes a **draft** pull request on the owner's fork of werkzeug,
never on the real project (spec §10). The publisher (`live/publisher.py`) is the only code that
holds the GitHub token, so its rules are checked before anything is written:

- **The owner's fork only.** `DEMO_REPO` must belong to the token's user, be a fork and not be
  archived; the pull request goes from a new `tracerepro/{job}` branch to a branch of that same
  fork. The token is fine-grained and scoped to the fork by the owner, so GitHub would also
  refuse any other repository; the check makes the refusal ours and early (the server will not
  start with `--publish` if the fork fails it).
- **The code the patch was made for.** The fork's base branch (`DEMO_BASE`, `demo-base`) must
  point at the bug's `c_bug`. The files the patch touches are read from that commit, the
  harness's diff rules are checked again, and the patch is applied on the host with the same
  `git apply` step the sandbox uses. Only edits of existing files are published.
- **Only clean patches.** A run whose submitted patch did not run clean is reported in the job
  status, not published.
- **Model text is inert.** The model's explanation goes into a fenced text block, longer than
  any backtick run in it; `@` mentions and issue references (`#12`, `owner/repo#12`, `GH-12`)
  are broken with a zero-width space, so no one is notified and no upstream issue gets a
  "mentioned this" link. Title and commit message are written by the harness.
- **The token stays put.** Read from `.env`, never `os.environ`; sent only to `api.github.com`;
  redirects are refused (Python's `urllib` would otherwise repeat the `Authorization` header to
  the new address); removed from every error message; hidden in reprs.
- **Standard library only.** `urllib` instead of a GitHub client library: a dozen calls do not
  justify another dependency holding the token.

The fork must keep GitHub Actions disabled (the default for forks), so model-written code never
runs in CI there; the owner sets this when creating the fork (P6.3).

## 2026-12-04: Publisher rules for an owned demo repository

The owner changed the demo's target (2026-12-04): draft pull requests now go to our own public
repository, `Esteban-Gonzalez-Cer/bookstore-demo` (a small FastAPI app with planted bugs), not to
a fork of werkzeug. A crash event carries `release`, the git SHA the running app was built from.
The publisher's rules change with it (#99); the rest of the 2026-11-27 entry stands (clean
patches only, diff rules checked again, only edits of existing files, always a draft, inert
model text, the token in `.env`, `api.github.com` only, no redirects).

- **Exactly `DEMO_REPO`, owned, not a fork, not archived.** The name GitHub returns must match
  (a renamed repository answers with a redirect, which is refused, or another name, which is
  refused), and its owner must be the token's user. A fork is now refused: the demo publishes to
  its own repository only.
- **The `tracerepro-demo` topic.** The token's user owns other repositories, and the
  fine-grained token's scope is set in GitHub's settings, out of the harness's sight. The topic
  is a second, deliberate marker the owner sets by hand on the one repository that may receive
  AI-written pull requests, so a mistyped `DEMO_REPO` naming another of the owner's
  repositories is refused before anything is written. The server checks it at start-up.
- **The release must be in `main`'s history.** The new commit's parent is the release, and the
  files the patch touches are read from it, so the patch lands on the code that crashed. The
  release must be a full 40-hex SHA (no branch names, no short SHAs), be a commit
  (`git/commits/{sha}`), and be an ancestor of `DEMO_BASE` (`main` by default): GitHub's compare
  API must say `ahead` or `identical` with the release as the merge base; `behind`, `diverged`,
  a 404 or anything else refuses. Why: the repository is public, anyone can fork it, and GitHub
  serves a fork's commits by SHA through the parent repository's API too. Without the ancestry
  check, a crash event naming a commit pushed to someone's fork would have us build a branch,
  under the owner's name, on code the owner never wrote. The fixed `demo-base == c_bug` pin
  goes: each crash names its own release.
- **The replay result.** When the fixed app has been tried on the request that crashed (S5), the
  PR body says so with the status code ("200 OK"); the response body is the app's text, so it is
  capped and made inert like the model's.

## 2026-12-04: Crash intake and incidents for the live demo (S3)

- **The app uses the real Sentry SDK; we wrote the receiver.** The bookstore app reports with
  the official SDK (3.x) to a Sentry-compatible endpoint in our backend (`live/ingest.py`),
  not to a Sentry account. Nothing leaves the Mac except writes to Supabase. The endpoint
  checks the DSN key in constant time, caps the body at 1 MB as sent and again while gzip is
  undone (so a small compressed body cannot grow past the cap), reads only `event` items, and
  answers 429 past 60 events a minute (the SDK backs off).
- **An event is rebuilt into the payload the benchmark measured** (`live/sentry_event.py`), not
  passed through. Frames run from the first in-app frame to the innermost; only in-app frames
  keep source lines and variables; paths are repo-relative and must be library source;
  addresses are masked; and every text is cut to `payload_check`'s limits, which the result must
  pass. B2 was measured on that shape, and a raw SDK event carries much more (the SDK's details,
  breadcrumbs, the request).
- **Framework frames' variables are dropped, at the app and again here.** A check on 2026-12-04
  found that the SDK attaches local variables to every frame, and the web framework's frames
  hold the raw ASGI request, `Authorization` header and cookies included. The app's
  `before_send` now drops them, and the converter would drop them anyway.
- **The request is kept apart, for the replay only.** Its method, path, query and JSON body are
  saved next to the payload on the Mac (`runs/live/incidents/<id>/`). They never reach the model
  (the benchmark's payloads had no request) and never reach Supabase; the dashboard sees the
  method and path. The SDK only captures the body on routes defined after `sentry_sdk.init`,
  so the app now starts reporting before its routes are imported
  (Esteban-Gonzalez-Cer/bookstore-demo#1).
- **One incident per fingerprint:** the exception type plus the innermost in-app file and
  function. A new fingerprint queues one fix; a known one only counts. Fixes run one at a time,
  at most 5 a UTC day, counted in Supabase so a restart does not reset the cap. A failed fix is
  not retried unless a person asks (`retry_fix`), within the same cap.
- **Dashboard buttons are pulled, not pushed.** The backend polls `commands` every 3 s. It runs
  only the three known names with exactly their arguments, refuses a command older than 5
  minutes, and logs who asked. The Mac never accepts a connection from the internet.
- **The Supabase secret key** is read from `.env` only, sent only to
  `https://<ref>.supabase.co` (or the local stack on loopback), in the `apikey` header and
  never as a Bearer token (Supabase's guidance for its non-JWT keys). It never crosses a
  redirect and is scrubbed from errors.

## 2026-12-04: Live fix jobs, the preview and the replay (S4, S5)

- **A live manifest has no `c_fix`.** Our own app has no maintainers' fix, so `c_fix` became
  optional, only for manifests the live demo makes in memory (`live-<sha12>`). The evaluator
  reads it through `Manifest.fix_commit`, which refuses a live manifest, so one can never be
  graded by mistake; a test pins that every benchmark manifest still has one, and their YAML is
  byte-for-byte unchanged.
- **The release must be in `main`'s history before anything is built from it.** It is checked in
  a local clone (`git merge-base --is-ancestor`), on top of the publisher's check through
  GitHub's API. Why: GitHub serves a fork's commits through the parent repository, so a release
  naming someone's fork commit would otherwise be built, tested and shown to the model.
- **The same image builder and sandbox as the benchmark.** The app's lock is read at the release
  and must pass the harness's lock rules (exact pins, no options such as `--index-url`); the
  image is `bug_env:live-<sha12>`, built once per release.
- **The baseline is the app's tests that pass twice at the release**, cached per release. None
  passing refuses the job: B2's "no regressions" check would mean nothing.
- **A second, independent sandbox run of the final patch** before the replay, rather than
  trusting the pipeline's own run.
- **The preview reuses the bug image with the fixed tree mounted read-only.** The image's
  editable install points at `/repo`, so no second build is needed and no patched code runs at
  build time. It runs with the sandbox's hardening on an internal Docker network (no internet,
  no route to the Mac, no published port), with no DSN or secret, and is removed afterwards.
  The request is sent from a second, one-shot container on that network, using the standard
  library only.
- **The replay runs before and after.** "500 before, 200 after" is shown, not assumed. "Still
  failing" ends the job with no PR. "Did not crash on its own" (the request needed earlier ones;
  LIMITATIONS.md) does not stop it, and the PR says what the replay got. A preview that fails to
  start does not condemn a fix the tests passed; the timeline says so.
- **Checked for real on 2026-12-04**, with a hand-written fix for the search crash in place of the
  model's (no model call). The run built the image and ran the baseline twice (29 tests), then
  the sandbox (29 of 29) and the replay (500 before, 200 after). The discount crash replayed as
  "not on its own" (404), and an empty patch as "still failing". It took about 25 s, and left no
  container or network behind.

## 2026-12-04: The live demo's dashboard (S7)

- **React, Vite and TypeScript, talking only to Supabase.** All reads and the one write (a
  command row) go through row-level security as the signed-in user; the page holds only the
  publishable key. The allow-list check on the page (`is_allowed()`) only picks which screen to
  show: the database is the gate.
- **The page refuses a secret key.** `readConfig` stops on an `sb_secret_` or service-role key,
  and the build scans its output for secret keys, tokens, secret variable names and source maps
  (`scripts/check-bundle.mjs`, also in CI). Why: a secret key in a public page would give
  anyone full access to the database.
- **Two Content-Security-Policies.** Vercel's header allows `*.supabase.co` (the header file
  cannot know the project), and the build adds a `<meta>` policy naming the exact project. A
  browser applies both, so the page can reach its own project and nothing else. No inline
  scripts or styles, no outside fonts or images, no framing.
- **Model and backend text is always plain text.** No `dangerouslySetInnerHTML`; React escapes
  it. PR links are shown only for plain `https://github.com/` addresses (no username or
  password in them); a test feeds an HTML payload in the model's explanation.
- **Sign-in:** email and password (confirmation on, at least 10 characters with lower case,
  upper case and a digit, checked again by Supabase), GitHub and Google, password reset; the PKCE
  flow; one message for every failed sign-in, and the same answer to every reset request.
- **Polling plus Realtime.** Realtime pushes incident and timeline changes; the overview also
  polls (health every 10 s, the rest every 30 s), so a dropped live connection only slows it.
- **A sample-data mode for development only** (`npm run dev:sample`), loaded behind
  `import.meta.env.DEV`, so production builds leave it out; checked by building with the flag set.
- **Supply chain:** exact versions and a lockfile, `npm ci`, install scripts off (`.npmrc`).

## 2026-12-05: Projects: linking the owner's own repositories (C1)

The owner asked to connect repositories and deployed servers from the dashboard, as Vercel or
Render do, instead of one hard-wired app on the Mac. Chosen with the owner: crashes from apps
hosted anywhere, through a public receiver on Supabase; a GitHub App; only the owner's own
repositories; Python web apps with the preview and replay kept. C1 is the data model.

- **A project is a linked repository plus how to run it**: branch, Python version (3.10–3.13),
  lock file, ASGI or WSGI with a `module:attribute`, health path and the deployed server's
  address. The database refuses anything else: `https://` and a public host name only (no IP,
  port, path or user), no `..` in paths, and a module pattern that cannot carry a command. The
  app is started from an argument list, never a shell (C4).
- **Repositories come only from GitHub's own answer.** `github_repos` is written by the backend
  after asking GitHub with the App's key (C3); a browser cannot add one, so a project can only
  point at a repository the owner installed the App on.
- **A changed project is checked again.** A new project, or a change to how it is built, started
  or reached, goes back to "checking" (a trigger) until the backend checks it. Status, key and
  author are not columns a person can write.
- **Each project has its own DSN key**, 48 random hex characters made by the database, readable
  by allowed users (it goes into their app's settings) and changed only by `rotate_dsn_key`.
- **Raw crash reports are the service role's only.** The public receiver stores them through
  `accept_raw_event`, which also enforces 60 events a minute and 500 waiting per project. The
  backend converts each with the tested `sentry_event.convert` and deletes it, also when it is
  rejected, so an app's request data does not stay in the database.
- **Still one allow-list.** Every allowed user sees every project: this is the owner's tool, not
  a service for strangers. At most 20 projects (each is health-checked every 10 s).
- **Tested** with pgTAP on a local Supabase: 146 checks, 49 of them new (refused addresses and
  modules, protected key and status, a stranger's delete removing nothing, the rate and backlog
  limits, cascade on delete).

## 2026-12-05: The public crash receiver (C2)

Apps hosted anywhere send their crash reports to a Supabase Edge Function, `ingest`, instead of
to the Mac, which still accepts no connection from the internet.

- **Same rules as the local receiver** (`live/ingest.py`, S3), ported to TypeScript with only Web
  APIs and no imports: POST to `/api/<project>/envelope/` or `/store/` only; 1 MB as sent and
  again while unzipping; `event` items only, at most 50; the project's key compared in constant
  time (both sides hashed first, so the length does not leak).
- **No way to probe for projects.** An unknown project and a wrong key get the same 401, and the
  comparison runs in both cases.
- **The database keeps the limits.** `accept_raw_event` counts per project and minute (60) and
  per backlog (500), so the limits hold across the function's many short-lived copies; the
  function turns them into 429 with `Retry-After: 60`, which the SDK honors.
- **It stores, it does not convert.** The report is stored as sent; the Mac converts it with the
  tested Python code and deletes it. One converter, already reviewed, instead of two.
- **JWT checking is off for this function only** (`verify_jwt: false`), because a Sentry SDK
  sends its DSN key, not a Supabase token. The function uses the service key Supabase injects
  into it; nothing is pasted or stored by us.
- **Tested** with `deno test` and a fake database (gzip, a zip bomb, wrong and missing keys, bad
  lengths, too many items, limits, a database failure), in CI on Deno 2.1, the version of
  Supabase's Edge Runtime; and once end to end on a local Supabase: a real `sentry_sdk` crash was
  stored in `raw_events` with its release, and a wrong key was refused with 401.

## 2026-12-05: The GitHub App and per-project fixes (C3, C4)

- **A GitHub App instead of a personal token.** The owner picks repositories on GitHub's page;
  the key stays on the Mac; each job gets a 1-hour token for one repository. The old
  `GITHUB_DEMO_TOKEN`, `DEMO_REPO` and the `tracerepro-demo` topic are retired: an installation
  token cannot ask GitHub "who am I", so the owner rule is now the repository's own owner
  (`GITHUB_OWNER`, a person) and the project row.
- **GitHub's answer is the only source of repositories.** `sync_repos` lists installations and
  their repositories and keeps the owner's own, not forks, not archived; the installation number
  GitHub puts in the return address is ignored. Before each check and each pull request the
  repository is looked up again by its number.
- **A project is checked before it can be fixed.** The branch, a pinned lock file with pytest,
  sentry-sdk and the server, and `pyproject.toml` or `setup.py`; GitHub being down leaves it
  "checking" for the next round. A status is written only if the project did not change meanwhile
  (its `updated_at`), so an edit during a check is checked again instead of being marked ready.
- **Fix jobs read the project.** Branch, Python, lock file, ASGI or WSGI and module, health path;
  clone, lock, image and baseline caches are named by the repository's number, so two
  repositories never share them. The limits stay global (one fix at a time, 5 a day: one plan).
- **Public health checks** for every ready project, with the address rules in docs/SECURITY.md.
- **The old webhook server no longer publishes**; publishing belongs to projects.

## 2026-12-05: Dashboard projects and the bookstore as the first project (C5, S8)

- **Pages per project**: a projects list as the home page, New project (Connect GitHub, import,
  settings form), and each project's Overview, Incidents and Settings. The form uses the
  database's own rules, so a mistake shows next to its field; the database still decides.
- **Settings show the DSN and setup lines**, with `release` read from Render, Railway or Vercel's
  commit variable, since a fix needs the deployed commit. Rotate key asks first; Delete asks for
  the project's name.
- **The bookstore demo is a project like any other**, created through the page. Its traffic
  simulator is kept but only for a copy on the Mac (`make demo-backend PROJECT=N`): pretend
  shoppers, about one request every 1.5 seconds, for at most 10 minutes, to `http://127.0.0.1`
  only. Offering it for other projects would send automated load to real sites.
- **Not done here: the real run.** It needs the owner's GitHub App, the database migration and
  the receiver deployed (docs/demo/PROJECTS.md); until then everything is tested with fakes and
  a local Supabase.

## 2026-12-06: Ten fix attempts a day

The first real run used three of the five daily attempts on failures that never reached the AI
(Docker Desktop off, then the Claude command line signed out). The owner raised the limit to 10
a UTC day (`MAX_FIXES_PER_DAY`, shown on the dashboard); `--max-fixes-per-day` still overrides
it. Still one fix at a time.

## 2026-12-06: Pre-presentation audit, part A: what crash reports can do

A read-only audit (backend, database and receiver, dashboard, live headers) found no data leak,
no command injection and no repo code running on the Mac. The fixes come in four PRs by focus;
this one covers what a crash report (sender-controlled, or sent with a leaked DSN) can cause.

- **One unreadable report cannot block the queue.** A report nested too deeply for Python's
  JSON reader made the whole batch fail on every poll. The batch is now read report by report
  when that happens; the bad one is dropped.
- **Draft PR text stays inert.** Function names must look like Python names (else `?`), the
  crash line in the PR cannot leave its code span (no backticks or line breaks), and invisible
  or text-reordering characters are removed.
- **Bounded incidents.** At most 50 new incidents per project and UTC day; only the last 100
  crashes stay in memory (older ones are read from disk).
- **Fixes that cannot run are refused before they count.** A release that is not a full commit,
  or a project that is not ready, no longer uses one of the day's fixes.

## 2026-12-06: Pre-presentation audit, part B: fix jobs that cannot get stuck

- **The fix worker survives anything.** A Supabase error while starting or ending a fix used to
  kill the worker and leave the incident "fixing" forever (Retry refused it). Store errors are
  now caught and logged; the next fix still runs.
- **Restart recovery.** At start-up, fix jobs left queued or running are marked failed and their
  incidents `not_fixed`, with a timeline note; a "fixing" incident with nothing running can be
  retried.
- **Git has a 10-minute limit** per command and ignores this Mac's saved git settings
  (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`): no credential helper or LFS filter
  runs, so the owner's own login is never used by accident.
- **Private repositories build.** The image builder's clone is made first with the App's pass,
  so the builder never fetches without it; dashboard messages show the home folder as `~`.
- **The traffic simulator** keeps going after an odd reply.

## 2026-12-06: Pre-presentation audit, part D: the database cannot fill up

Migration `20261207000000_limits.sql` (the owner runs `npx supabase db push`):

- **Tighter receiver limits.** At most 100 reports waiting per project (was 500), and at most
  50 MB waiting in total across all projects, measured as stored (`pg_column_size`). Past either,
  the receiver answers 429 and the SDK waits. Before, someone holding a few projects' DSNs could
  fill the free plan's 500 MB with 1 MB reports while the Mac was off.
- **Hourly cleanup.** `prune_old_rows()` deletes health checks older than 7 days, per-minute
  counters older than 1 day, handled commands older than 30 days, and crash reports still
  waiting after 2 days (they may hold an app's request data). Incidents, timelines and fix jobs
  stay: they are the record. It runs as the caller (`security invoker`), is callable by the
  service role only, and the backend calls it every hour (`live/cleanup.py`; errors are logged
  and the next hour tries again).
- **Not done here: functions private by default.** Postgres lets everyone run a new function
  unless it is revoked; that default is global (a per-schema rule cannot remove it) and would
  also reach extensions enabled later, so it is left as a follow-up. Every function so far
  revokes it explicitly, and the tests check each one.

## Open (spec §16)

- Real deadline (the plan assumes 12 weeks from 2026-11-01).
- Where the write-up is published.
- (Settled: the final repository list is the 9 libraries above; jinja2, httpx, itsdangerous and
  markupsafe yielded no usable fix, rich and typer none that passed.)
