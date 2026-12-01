# Can an AI fix a library bug from a crash report alone?

*A small, careful benchmark of an AI model fixing real bugs in Python libraries. Every number
below comes from [`results/tables.md`](../results/tables.md),
[`results/b2/tables.md`](../results/b2/tables.md) or the documents linked next to it.*

## The question

When a program crashes in production, an error tracker such as Sentry records a crash report:
the error message, the chain of function calls that led to it (the stack trace), nearby code
and the values of local variables. A developer reads it, finds the faulty code and writes a fix.
How much of that can an AI model do with nothing but the report and the library's source code?

1. How often does the model's patch pass the tests the library's maintainers wrote for that
   exact bug?
2. Does it help to make the model first write a test that reproduces the crash (a "repro"),
   before it writes the fix?
3. When it fails, why?

The model is Claude Sonnet 5.5, called through the Claude command-line tool. Only one model was
tested, so nothing here says anything about other models.

## How it was tested

**Real bugs, synthetic crash reports.** Each bug is a real, already-fixed bug from a pure-Python
library (Flask, Werkzeug, Jinja, Click, marshmallow, Starlette, tomlkit and others). The harness
runs the maintainers' regression test on the code just before the fix, and formats the crash
like a Sentry report. These reports are **synthetic**: built in the lab, not taken from anyone's
production system. Frames from the test file are removed, and no issue text, commit message or
pull-request description is included.

**What the model sees.** The crash report plus the library files named in the stack trace and
the files they import, up to a fixed size. Tests are never shown. The model cannot browse, run
tools or read files on its own.

**A locked-down sandbox.** Everything the model writes runs as untrusted code in a Docker
container with no network, no access to the host's files or secrets, limits on processes,
memory and time, and checks that the result was not forged. Three rounds of attack by a
"red-team" agent broke no containment ([`SECURITY.md`](SECURITY.md)).

**A held-out grader.** A patch is graded correct when the maintainers' regression test (the
"oracle", which the model never sees) passes and the library's other tests still pass. Each bug
gets 3 independent trials per pipeline, and a bug counts as **solved** when at least 2 of its 3
trials are correct.

**Rules written before the results.** For both studies, an analysis plan (which numbers, which
tests, which intervals) was committed and tagged in the repository before the final run
([`ANALYSIS_PLAN.md`](ANALYSIS_PLAN.md), [`ANALYSIS_PLAN_B2.md`](ANALYSIS_PLAN_B2.md)). This
is pre-registration inside the project, not with an outside registry. All analyses are
exploratory.

**A reading of every correct patch.** Every patch graded correct, and a random sample of
rejected ones, was read next to the maintainers' fix. An AI reviewer (Claude Opus 5.5) did the
first pass; the project owner checks a random sample.

Two terms help with the numbers below. A **95% confidence interval (CI)** is the range of true
success rates that fit the result reasonably well; with about 30 bugs these ranges are wide. The
**McNemar test** compares two pipelines on the same bugs, looking only at bugs one pipeline
solved and the other did not; its p-value says how surprising such a split would be if the
pipelines were really equal.

## Study 1: reproduce first, or patch directly?

30 bugs from 9 libraries, two pipelines, 180 trials ([`RESULTS.md`](RESULTS.md)):

- **Pipeline A (repro first)** must write a test that reproduces the crash, and that test must
  pass a strict check before the model may patch.
- **Pipeline B (direct patch)** goes straight to the patch.

| | Pipeline A | Pipeline B |
|---|---|---|
| Bugs solved | **21/30** (70%; CI 51% to 85%) | **24/30** (80%; CI 61% to 92%) |
| Tokens per run (mean) | 128,208 | 66,404 |

20 bugs were solved by both and 5 by neither. Of the bugs only one pipeline solved, A had 1 and
B had 4. That split is unremarkable (exact McNemar p = 0.375). The paired difference, A minus B,
was −0.033 (CI −0.144 to +0.067).

**Reading:** no evidence that writing a repro first helps, and none that it hurts. A real
difference of 10 to 15 points would fit these intervals. What is clear is the cost: A used
about twice the tokens.

The failure labels show where each pipeline lost:

- **B failed mostly for lack of information**: 15 of its 22 failed trials. In 6 the code that
  needed changing was never shown ("fault-localization miss"); in 9 the crash report lacked a
  deciding fact, such as a setting hidden inside an object or an earlier call that produced the
  bad input ("State Deficit", judged by hand).
- **A failed mostly at its own first step**: 17 of 25 failed trials ended at the reproduction
  stage, because the test it wrote did not count as a faithful reproduction.

After this study the owner retired Pipeline A and set out to improve B.

## Study 2: an improved direct-patch pipeline on fresh bugs

Pipeline **B2** is B with four additions ([`RESULTS_B2.md`](RESULTS_B2.md)):

- fix rules in the prompt, taken from the owner's review of the first study, such as removing
  the mechanism that causes the bug rather than its effect, and keeping what the caller asked
  for;
- a **crash check**: with its patch, the model sends a small test of the crash. The harness runs
  it on the buggy code and again with the patch. It is a soft signal and never blocks a patch;
- one **file request** for up to 3 more library files;
- retries at higher effort.

B2's settings were tuned on the first study's bugs, so both pipelines were compared on **28 fresh
bugs** that no model had seen, with a new plan frozen before the run. 168 trials.

| | Pipeline B | Pipeline B2 |
|---|---|---|
| Bugs solved | **17/28** (61%; CI 41% to 78%) | **18/28** (64%; CI 44% to 81%) |
| pass@3 (any trial correct) | 17/28 (61%; CI 41% to 78%) | 21/28 (75%; CI 55% to 89%) |
| Fault-localization misses (failed trials) | 8 | 3 |
| Tokens per run (mean) | 81,889 | 103,210 |
| Agent time per run (mean) | 17.1 s | 30.8 s |

The bugs split 1 to 0 (werkzeug-3110 for B2), which is no evidence of a difference (exact
McNemar p = 1.0). The paired difference, B2 minus B, was +0.059 (CI +0.000 to +0.131).

**Reading:** B2 is at least as good as B and costs more: about a quarter more tokens and nearly
twice the time. Its file requests close a real gap, code the model was never shown, and that one
change turned werkzeug-3110 from 0 of 3 into 2 of 3 ([`CASE_STUDIES.md`](CASE_STUDIES.md)). Its
fix rules did not measurably improve fix quality. B2 became the pipeline for the project's demo,
without any claim of better fixes than B.

The audit found that the grader's verdicts hold. No patch graded correct was a non-fix in either
study. In the second study, 0 of 14 sampled rejections were real fixes (false-negative rate 0%,
CI 0% to 23%). The owner's second review of the second study's audit sample is still to do.

## Surprises

**1. A's strict gate cost more than it gave.** A's tests were often good (71 of 90 runs produced
a valid repro), but a strict gate turns every imperfect repro into a failed trial, and a repro
cannot add information the crash report lacks. Five of A's nine unsolved bugs were ones where
the report lacked a deciding fact or the code to change was not shown.

**2. "Correct" is generous.** In the second study's audit, about 1 in 6 correct trials, in both
pipelines, fixed the symptom rather than the cause (B 9 trials, B2 8). On click-3482, every
patch made the test runner's buffer ignore `close()`, while the real problem, a pager closing a
stream it does not own, stayed. The maintainers also wrote other new tests checking wider
behaviour. On the bugs that have such tests, only 3 of 12 (B) and 3 of 13 (B2) correct trials
passed them. In the first study, 35 of 133 correct trials
(26%) differed from the maintainers' fix in a way a reviewer would note.

**3. A model's own test is a weak judge.** B2's crash check was usable (it reproduced the crash
on the buggy code) in 73 of 84 trials, and 68 of those 73 submitted patches passed it. But 17
patches that passed their own check were graded incorrect by the maintainers' tests. On
tomlkit-698, every patch passed its check, and two of three were still wrong; the one the audit
read removed the crash by giving a user's function fewer arguments than it asked for. The check
tests the case the model thought of, and that is the case it fixed.

**4. Sensible-looking improvements did not help.** After the second study, two switches were
tried on the three bugs B2 solved only once ([`DECISIONS.md`](DECISIONS.md), Phase 5c): asking
for single functions instead of whole files, and one chance to repair a crash check that did not
reproduce. They gave 1 correct trial of 9, against 3 of 9 for B2 on the same bugs, at higher
cost. Three trials per bug cannot tell these apart, but there was no sign of help, and the
switches were not adopted.

**5. Older bugs looked easier.** In the first study, bugs fixed before the model's stated
training cutoff were solved far more often (A 15/16, B 14/16) than later ones (A 6/14, B 10/14);
in the second, 13 or 14 of 19 against 4 of 9. One B2 patch on a 2024 bug (jinja2-1702) is
identical, byte for byte, to the maintainers' fix. This is not proof of memorisation, since
library and difficulty are mixed into the split, but a benchmark built only from older fixes
would overstate what these agents can do.

## Limitations

- **Small samples.** 30 and 28 bugs. Only large differences can be detected, and the intervals
  above are wide.
- **One model**, reached through one command-line tool, whose version is part of the setup.
- **Synthetic crash reports.** They start at the outermost library frame; a real report would
  also show the application's own frames, and its variables could contain anything.
- **Python libraries only**, and only crashes whose stack trace enters library code. Bugs whose
  test environment could not be pinned were left out.
- **An imperfect grader.** Maintainers' tests sometimes check choices the crash report does not
  reveal, such as an exact message. In the first study's sample, 1 or 2 of 12 rejected patches
  were valid fixes (8% to 17%, wide intervals).
- **The auditor is an AI from the same vendor as the model under test.** The owner checked a
  sample in the first study (18 of 20 decisions agree); the second study's check is not done yet.
- **The second test set** reaches back to late 2024 (19 of 28 bugs are before the cutoff) and
  holds three bugs that read more like missing features than crashes.
- **Isolation has limits.** Results are written inside the sandbox and could in principle be
  forged by a malicious patch; several checks make that hard, not impossible.

The full list is in [`LIMITATIONS.md`](LIMITATIONS.md).

## Where a tool like this could fit

**No business interviews were done.** The development plan called for about ten conversations
with teams about how they handle production bugs, and a go/no-go decision from them. That track
was not carried out. The owner sketched example incident scenarios instead; they are not
evidence of demand or of how teams work. This project is a portfolio piece and a measurement,
not a validated product. What follows is reasoning from the results; invented scenarios are
marked.

**After a rollback, not instead of one.** A run takes seconds to a few minutes, a fifth to two
fifths of the bugs were not solved, and about 1 in 6 "correct" patches fixed a symptom. So the
tool cannot be the way to stop an outage. Restoring service (rolling back, switching off a
feature) comes first; the tool can then work on the stored crash report.

> *Illustrative scenario (invented; not from an interview or a real incident).* After an
> upgrade, a web service fails on some requests with a `KeyError` inside a library. The on-call
> engineer rolls back. Later, the tool turns the crash report into a patch and a crash check in
> a **draft** pull request on the team's fork, which a developer reviews the next morning.

**As a reviewed draft pull request.** Symptom fixes, narrow fixes and checks that pass on wrong
patches all say a person must review the patch. The useful output is a draft with the patch, the
reasoning, and the crash check as a candidate regression test. The reviewer's first questions:
does the fix sit at the right layer, and does it hold for inputs next to the one that crashed?

**Not for configuration, infrastructure or data incidents.** The tool can only fix what the
code and the crash report reveal. When the cause is a bad setting, a failing dependency service
or a malformed record in a database, the deciding fact is outside the report (the State Deficit
seen on 7 of 30 bugs in the first study), and the fix is often not a code change at all.

> *Illustrative scenario (invented).* A nightly job crashes because one database row holds a
> date in the wrong format. The stack trace points into a parsing library, but the right fix is
> to correct the data and validate it at import; a library patch that tolerates the bad value
> would hide the problem.

## Takeaways

- On real library bugs, given only a crash report and the source, one current model fixed
  roughly three fifths to four fifths of them under a strict, held-out grader (61% to 80% of
  bugs solved, across the pipelines and studies).
- Forcing a reproduction test first did not improve that, and doubled the cost.
- The one change with a visible effect was letting the model ask for code it could not see.
- What remains is mostly wrong patches on code the model could see, some of which look right to
  the model but not to the maintainers, and facts the report does not contain.
- "Passes the tests" and "is the fix a maintainer would merge" are different things; telling
  them apart means reading the patches.

More: [`CASE_STUDIES.md`](CASE_STUDIES.md) (four bugs end to end),
[`METHODOLOGY.md`](METHODOLOGY.md), [`AUDIT.md`](AUDIT.md), [`AUDIT_B2.md`](AUDIT_B2.md). Every
table can be rebuilt from the committed results with `make analyze`, with no model, no Docker
and no keys.
