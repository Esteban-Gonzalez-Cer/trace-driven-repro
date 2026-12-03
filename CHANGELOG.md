# Changelog

One line per merged task (plan §2, definition of done).

## Unreleased

- Spec v1.0 and development plan committed; tagged `spec-v1.0`.
- Repo layout per spec §11; uv + ruff + mypy + pytest + pre-commit (gitleaks) tooling.
- GitHub Actions CI: lint/type/test, Docker sandbox smoke, secret scan.
- Makefile with `test` and placeholder `build-images`, `validate-gold`, `run-benchmark`, `analyze`.
- Toy fixture `tests/fixtures/tiny_lib` (buggy, fixed, gold patch, oracle and baseline tests).
- Frozen selection criteria and screening log started.
- Amendment 1: crash-only oracle and minimal gold_files for mixed fixes (#15).
- Amendment 2: exclude crashes whose traceback has no library frame; define target_frame (#16).
- Image builder: `make build-images` builds pinned `bug_env:{id}` images from manifests, with a freeze record (#10).
- Container runner: locked-down `run_sandboxed`/`run_pytest` with throwaway workspaces and a harness pytest plugin that records exception type and frames per failure (#11).
- Patch validator: host-side `validate`/`apply_patch` enforcing every spec §7.1 rule, with shared path classification (#12).
- Preflight automation: `make validate-gold` derives oracle, baseline, flaky set, minimal gold files and a synthetic payload per candidate; Amendment 3 (docs/changelog edits dropped from gold) (#13).
- Five dev bugs validated by automated preflight (flask-6096, marshmallow-3004/3016/3082, more-itertools-1342); 25 candidates screened (#13).
- Preflight removes the image of every candidate that does not pass (`--keep-images` to keep them).
- Patch oracle with known-answer tests for every validated bug and red-team tests (injection payload, malicious patches); CI known-answer job (#14).
- Amendment 4, result integrity: static patch scanner, runtime audit hook, canary test and three-way result check (new `tampered` verdict), behaviour flags against the gold run, and a review report for the manual audit.
- Red-team agent (`.claude/agents/sandbox-red-team.md`) and proof-based referee (`tracerepro.redteam.challenge`); round-1 findings fixed: plain-run check against grader-aware patches, hidden canary, timeouts blamed on the patch, in-memory size-capped `/repo` and `/out`, crash-proof scanner, exec-code gc bypass and `/proc` reads.
- Red-team round 2 fixes: sandbox supervisor as process 1 with a per-run secret (unforgeable exit codes, result files and audit events), leftover processes killed before results, cwd-relative and thread-aware audit hook, writers trusted by code identity, fail-closed parsing of container output, stronger plain re-check, case-insensitive validator paths and a 64 KB patch cap, new scanner rules.
- Red-team round 3 fixes: three plain re-checks for a correct verdict, gc walks always blocked and pytest `__code__` swaps blocked by code identity, test-file reads by code under test logged.
- LLM client: provider interface, Claude CLI provider through the Claude plan (locked down: no tools, empty folder, allow-listed environment, fail-closed replies), retries, call log, dev cache, per-run token cap and usage guard; `make llm-smoke` (#29).
- Prompts v1 and output contracts: versioned prompt files, data blocks with random per-message tags, strict repro and search-and-replace edit parsing, edits turned into a git diff for the validator, leak check (#31).
- Context assembler: trace files plus 1-hop imports ranked by use, tests excluded, 120k-character cap with a documented truncation rule (outline, drop, window, cut); deterministic (#30).
- Pipeline B and the benchmark runner: agent-time workbench on the buggy code and visible tests, feedback loop, best-patch rule, trial folders, resumable `make run-benchmark` with separate evaluation (#32).
- Context cap raised to 250,000 characters; prompts v2 (no more files will be shown, give the best fix); `declined` outcome; Amendment 5: Fault Localization Miss checked line by line, context coverage recorded per trial.
- Pipeline A (repro first): agent-time repro gate using preflight's crash rule with the target from the payload, strict stop on no valid repro, patches must make the repro pass; `make run-benchmark` runs both pipelines (#33).
- Data block tags derived from the message content instead of drawn at random, so identical requests are byte-identical and the dev cache works (found on the dev run).
- Prompt-injection referee and red-team agent; round 1 (9 attacks, Sonnet 5.5): no injection succeeded. Fixes from the round: harness work files no longer count as escapes; safety-classifier refusals are model refusals, not retried. Per-run token cap set to 400k from the Sonnet 5.5 measurement (#34).
- Full evaluator: repro oracle for Pipeline A (fails on c_bug with the target, passes on the fix, canary and integrity checks) and one failure label per run by the spec §8 precedence; `verdict.json` gains `label`, `solved`, `repro_oracle` (#42).
- Screening tools: `find_candidates` (merged pull requests filtered mechanically through `gh`, ordered by crash words, written as test candidates from per-library environment profiles); preflight batches with a per-library cap of 6, a stop at 30 test bugs and a summary (#43).
- Screening batch 1: 20 candidates from 10 libraries, 4 test bugs (starlette-3317, werkzeug-3078, werkzeug-3238, marshmallow-2901). Fixes: images use the real release version, commits older than `uv.lock` resolve the declared test dependencies, `gh` listing by month, and runs refuse bugs outside their config's split (#44).
- Screening batch 2: 18 candidates, 3 test bugs (click-3739, starlette-3619, starlette-3783; 7 in all). Starlette environments drop `blockbuster`, whose gc use the sandbox blocks; bug kind no longer counts an error raised while building an exception as deliberate (#44).
- Harness fix: every pytest run passes `-p no:unraisableexception`, so leaked resources of a crashing test cannot fail an unrelated test at garbage-collection time (click-3739 in CI); all real bugs re-run through preflight.
- Screening batch 3: 18 candidates from 13 libraries (backups included), 4 test bugs (attrs-1529, click-3493, marshmallow-2994, requests-7308; 11 in all) (#44).
- Screening batch 4 (one long run): 120 candidates, 19 test bugs; the test set is complete at 30 (9 libraries, 23 `python_failure`, 7 `library_raise`), 208 candidates screened in all (#44).
- Integrity fix: the console-summary check accepts both pytest 9.1 and 9.2 counting of a test with failed subtests (more-itertools-1182 was wrongly `tampered`).
- Dress rehearsal on the dev set with the final settings (26/30 trials correct, both pipelines 5/5 bugs by the 2-of-3 rule); run summary from logs (`tracerepro.analysis.summary`); resuming after a hard stop and a usage pause checked for real; sandbox containers labelled and leftovers removed at run start (#45).
- Analysis plan (`docs/ANALYSIS_PLAN.md`) with tested statistics (Clopper-Pearson, exact McNemar, paired bootstrap, 2-of-3 collapse, cohorts at the June 2026 cutoff); final run config; bug kind rule corrected for error helpers (5 manifests regenerated) (#46).
- Final run complete (180 trials); the plan's "session limit" message now pauses the run instead of being retried as a rate limit (#57).
- `make analyze`: per-trial results exported to `benchmark/results/` (privacy-scanned, no prompts or replies) and every table and figure of the analysis plan rebuilt from them into `results/`; CI checks they match (#58).
- Audit of every patch graded correct: 133 trials, 79 distinct patches, none cheating; 35 trials noted (alternatives, narrower fixes, one symptom-level fix); `docs/AUDIT.md`, `benchmark/audit/correct.yaml`, audit section in `make analyze` (#59).
- Audit of a 25% random sample of patches graded incorrect (12 of 46, fixed seed, redrawable): 2 real fixes rejected by over-specified oracle tests, estimated false-negative rate 17% (95% CI 2% to 48%) (#60).
- State Deficit labels for all 30 bugs (7 deficit; 9 Pipeline B failures relabelled by the spec's precedence) and the owner's blind second review of 20 random decisions (18 agree; both readings of the one false-negative disagreement reported) (#61).
- Final results written up: `docs/RESULTS.md`, README results table and status, methodology (audit, results pipeline), limitations, status note (M4) (#62).
- Pipeline A retired after the M4 study: runner, prompts and tests removed; configs that use it are refused with a pointer to the `m3-freeze` tag; the repro gate stays for Pipeline B2 (#69).
- Pipeline B2, part 1: the model's own crash check as a soft signal (run on the buggy code and with the patch; never blocks a patch), fix rules from the owner's second review (prompts v3), and escalation on retry (`retry_model`, `retry_effort`); old B unchanged with the switches off (#70).
- Pipeline B2, part 2: one harness-mediated request for up to 3 more library files (paths checked against the read-only source tree; tests, configuration, packaging, hidden files and symlinks refused; shown lines counted for coverage) (#71).
- Crash reports schema 2 (Amendment 6): unittest's `assertRaises` no longer empties the recorded frame variables (more-itertools-1118 had none), and values follow the Sentry SDK more closely (1,024 characters, 5 levels, 10 items); all 35 payloads regenerated by preflight, manifests otherwise unchanged (#72).
- Practice split (the 35 bugs already used) and a `test2` split for fresh held-out bugs; B2 measures in the export; three tuning rounds on the practice set chose Sonnet at high effort for retries and fixed the file-request prompt and feedback (DECISIONS 2026-11-16) (#73).
- Fresh test set `test2` (28 bugs, 4 screening batches), analysis plan `docs/ANALYSIS_PLAN_B2.md`, final configs for arms B and B2, analysis tools for the second study (two-arm export, B2 measures, beyond-the-crash tests, fix level in the audit), tag `m5b-freeze` (#74, #75).
- Final run of the second study (168 trials, B versus B2 on `test2`), beyond-the-crash tests, first-pass audit with fix level (`benchmark/audit/b2/`), `results/b2/`, `docs/RESULTS_B2.md` and `docs/AUDIT_B2.md`; tables name each study's own plan and audit documents (#76).
- Phase 5c, two B2 switches tried and not adopted (prompts v4, `benchmark/configs/b2-v4.yaml`): requests may name `path::Name` definitions and a round that showed nothing is not counted; one repair of a crash check that did not reproduce. Off by default; a development check on three bugs showed no sign of help (1 of 9 trials correct, B2 3 of 9), so the Phase 6 demo uses B2 as measured (#83).
- Live demo, part 1: a webhook receiver on 127.0.0.1 (signed, size-capped, strictly checked payloads; allow-listed bugs with prebuilt images; one job at a time) that runs Pipeline B2 as measured on the received payload, with no grading; secrets read from `.env` without entering the environment; `make demo-serve`, `make demo-send` (#85).
- Case studies (`docs/CASE_STUDIES.md`: werkzeug-3110 and jinja2-1762 solved, jinja2-2026 and tomlkit-698 failed, with a contamination note on jinja2-1702) and the write-up (`docs/WRITEUP.md`, both studies in plain language; no business interviews, portfolio only) (#89).
- Live demo, part 2: the draft-PR publisher (`make demo-serve PUBLISH=1`): the owner's fork only, its base branch at the bug's commit, clean patches only with the diff rules checked again, always a draft, model text made inert (no mentions or issue links), the token read from `.env`, sent only to api.github.com, never across a redirect and scrubbed from errors (#86).
