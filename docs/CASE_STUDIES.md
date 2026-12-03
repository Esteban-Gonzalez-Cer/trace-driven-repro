# Case studies: two successes and two failures

Four bugs from the second study ([`RESULTS_B2.md`](RESULTS_B2.md)), followed from start to finish
through Pipeline B2. Each case shows:

- **the crash report** the model got (an excerpt of the synthetic payload: the exception and the
  frame that matters);
- **the crash check**: a small test the model writes with its patch to show the crash, run by
  the harness on the buggy code and again with the patch;
- **the patch** the model submitted;
- **the grader's verdict**: the maintainers' own regression tests, which the model never sees,
  run in the locked-down sandbox;
- **the audit note**: a person-style review of the patch next to the maintainers' fix
  ([`AUDIT_B2.md`](AUDIT_B2.md), [`benchmark/audit/b2/`](../benchmark/audit/b2/)).

A few terms, used throughout:

- A **trial** is one independent attempt at one bug. Each bug gets 3 trials per pipeline, and a
  bug counts as **solved** when at least 2 of its 3 trials are graded correct.
- **Pipeline B** sends the crash report and the library's source and asks for a patch.
  **Pipeline B2** adds three things: the crash check, one request for up to 3 more library files,
  and a retry at higher effort.
- The **first-pass audit** was done by an AI reviewer (Claude Opus 5.5) after the run, not
  blinded. The project owner's second review of a random sample is **still to do**
  ([`AUDIT_B2.md`](AUDIT_B2.md), section 5); two of the trials below (jinja2-2026/B2/2 and
  tomlkit-698/B2/2) are in that sample.

Excerpts are short. Raw model replies and logs stay out of the repository; the quotes below were
checked against the private-data patterns of `tracerepro.analysis.export` (home paths, e-mail
addresses, token patterns). Library code shown in diffs belongs to its project and keeps that
project's license, named in each case. Crash reports are condensed from the JSON files in
[`benchmark/payloads/`](../benchmark/payloads/).

## The four cases at a glance

| case | bug | B (3 trials) | B2 (3 trials) | what it shows |
|---|---|---|---|---|
| Success 1 | werkzeug-3110 | ✗✗✗ | ✓✗✓ **solved** | asking for a file found code B was never shown |
| Success 2 | jinja2-1762 | ✓✓✓ **solved** | ✓✓✓ **solved** | the ordinary success: the whole loop works |
| Failure 1 | jinja2-2026 | ✗✗✗ | ✗✗✗ | the deciding fact was not in the crash report |
| Failure 2 | tomlkit-698 | ✗✗✗ | ✓✗✗ | patches that passed their own check failed the maintainers' tests |

### One change from the proposed list

The plan for this document proposed **jinja2-1702** as the second success, because one B2 patch
on it is identical to the maintainers' fix. On a closer look it is a weak success: only 1 of 3
trials was correct (the bug is **not** solved under the 2-of-3 rule), and in all three trials
the model's crash check did not reproduce the crash, so the check played no part. **jinja2-1762**
replaces it: solved in every trial of both pipelines, with a check that reproduced the crash and
then passed. It is one of the 17 of 28 bugs that both pipelines solved. jinja2-1702 still appears, as a note in Success 2, because it carries the
study's clearest warning about contamination.

---

## Success 1: werkzeug-3110, the code to fix was never shown

**Library:** werkzeug (Pallets, BSD-3-Clause). Fixed upstream on 2026-02-13 (before the model's
stated training cutoff). Kind: `library_raise` (the library raises an error on purpose, here on
valid input).

**The bug.** `Response.make_conditional(..., accept_ranges=True)` is documented to set the
`Accept-Ranges` header. It only did so for a satisfiable range request, so an ordinary response
had no such header, and reading it raised `BadRequestKeyError`.

**The crash report** (excerpt of [`werkzeug-3110.json`](../benchmark/payloads/werkzeug-3110.json)):

```text
BadRequestKeyError: 400 Bad Request: The browser (or proxy) sent a request that this server could not understand.

  src/werkzeug/datastructures/headers.py, line 97, in _get_key
        raise BadRequestKeyError(key)
    key  = 'Accept-Ranges'
    self = Headers([('Content-Type', 'text/plain; charset=utf-8'), ('Date', 'Mon, 16 Nov 2026 09:02:57 GMT'), ('Content-Length', '0')])
```

The report has two frames, both inside the header container. Nothing in it points at
`wrappers/response.py`, the file the maintainers changed.

**Why Pipeline B failed all 3 trials.** The context builder shows the files in the traceback and
the files they import. `wrappers/response.py` is neither, so B never saw it. All 3 B trials are
labelled `fault_localization_miss`: the lines the fix changes were not in the context.

**What B2 did.** In every B2 trial the model used its one file request, asked for three files,
and got `wrappers/response.py` whole; one file per trial was refused as too large (trial 1 did
not get `sansio/response.py`; trials 2 and 3 did). Its first reply in trial 1 declined to guess
(excerpt):

> I am not making an edit. [...] I would need the caller's code in `sansio/response.py` to write
> a correct fix, and no further file requests are possible.

The harness answered that no more files could be shown and asked for the best fix from the code
in hand. The second reply read the docstring of `make_conditional` and set the header there.

**The crash check** (trial 1, first of four tests; model-written):

```python
def test_crash():
    resp = Response("", content_type="text/plain; charset=utf-8")
    resp.make_conditional(_environ(), accept_ranges=True, complete_length=0)
    assert resp.headers["Accept-Ranges"] == "bytes"
```

It reproduced the crash on the buggy code and passed with the patch.

**The patch** (trial 1; werkzeug code, BSD-3-Clause):

```diff
--- a/src/werkzeug/wrappers/response.py
+++ b/src/werkzeug/wrappers/response.py
@@ -755,6 +755,10 @@ class Response(_SansIOResponse):
             if "date" not in self.headers:
                 self.headers["Date"] = http_date()
+            if accept_ranges and "accept-ranges" not in self.headers:
+                self.headers["Accept-Ranges"] = (
+                    "bytes" if accept_ranges is True else accept_ranges
+                )
             is206 = self._process_range_request(environ, complete_length, accept_ranges)
```

Trial 3 wrote the same change without the `not in` guard.

**The maintainers' fix** sets the header one level down, inside `_process_range_request`, before
its early return (excerpt; werkzeug code, BSD-3-Clause):

```diff
-        if (
-            not accept_ranges
-            or complete_length is None
-            or complete_length == 0
-            or not self._is_range_request_processable(environ)
-        ):
+        if not accept_ranges:
             return False

         if accept_ranges is True:
             accept_ranges = "bytes"

+        self.accept_ranges = accept_ranges
```

**The grader's verdict.** Trials 1 and 3: **correct** (the oracle test
`test_advertise_accept_ranges` passes and the baseline holds). Trial 2: incorrect. It had the
same files as trial 3 but rewrote the `accept_ranges` property in `sansio/response.py`, which
does not make the header appear.

**The audit note** (`correct.yaml`): `ok`, fix level `other_layer`. "Sets Accept-Ranges in
make_conditional before range processing; the maintainers set it inside _process_range_request
before its early return. Same headers for callers."

**What it teaches.**

- This is the one bug that separates the two pipelines in the second study (B2 solved it, B did
  not), and the reason is plain: **B2 could ask for the file B never saw.** Across the study,
  fault-localization misses fell from 8 failed trials (B) to 3 (B2).
- The fix lands in a different place from the maintainers' fix. It gives callers the same
  headers, but a reviewer would likely ask to move it.
- Seeing the right file is needed but not enough: trial 2 had the same files as trial 3 and
  changed the wrong one. And 1 bug out of 28 is within noise for the headline comparison.

---

## Success 2: jinja2-1762, the ordinary success

**Library:** Jinja (Pallets, BSD-3-Clause). Fixed upstream on 2024-12-20 (before the cutoff).
Kind: `library_raise`.

**The bug.** The `select` and `reject` filters call a test function without passing the template
context. A test marked `@pass_context` then fails with "Attempted to invoke a context test
without context."

**The crash report** (excerpt of [`jinja2-1762.json`](../benchmark/payloads/jinja2-1762.json);
8 frames, two shown):

```text
TemplateRuntimeError: Attempted to invoke a context test without context.

  src/jinja2/filters.py, line 1783, in func
        return context.environment.call_test(name, item, args, kwargs)
    context = <Context {...} of None>
    name    = 'foo'

  src/jinja2/environment.py, line 594, in call_test
        return self._filter_test_common(
    context = None
```

The cause is visible in the report: the caller has a context, and the next frame receives
`None`.

**The crash check** (trial 1, first of four tests; model-written):

```python
def test_crash():
    env = make_env()  # registers a @pass_context test named "foo"
    t = env.from_string("{{ ['one', 'foo'] | select('foo') | list }}")
    assert "foo" in t.render()
```

It reproduced the crash on the buggy code and passed with the patch. Its other tests cover
`reject`, `selectattr` and a plain `select` that must keep working.

**The patch** (identical in all 6 trials of both pipelines; Jinja code, BSD-3-Clause):

```diff
-            return context.environment.call_test(name, item, args, kwargs)
+            return context.environment.call_test(
+                name, item, args, kwargs, context=context
+            )
```

**The maintainers' fix** (Jinja code, BSD-3-Clause):

```diff
-            return context.environment.call_test(name, item, args, kwargs)
+            return context.environment.call_test(name, item, args, kwargs, context)
```

The only difference is a keyword argument against a positional one.

**The grader's verdict.** All 6 trials **correct**.

**The audit note** (`correct.yaml`): `ok`, fix level `root_cause`. "Passes the context to
call_test, as the maintainers' fix does." Model's explanation (excerpt): "`prepare_map` already
passes `context=context` for filters, so select/reject should do the same for tests."

**What it teaches.** When the crash report shows where a value goes missing and the code is in
view, both pipelines fix the cause in one attempt, and the crash check adds a ready-made
regression test. It is also the kind of success that says least about the method, because of
the next note.

### A note on contamination: jinja2-1702

One B2 patch on **jinja2-1702** (trial 3; Jinja, fixed upstream 2024-12-19) is identical to the
maintainers' fix, byte for byte. The git diff of each change names the file's content before
and after by a hash, and they match: `d10fe9d..c2c7c19` in the model's diff, `d10fe9d06..c2c7c1937`
in the maintainers' commit. That trial asked for `runtime.py` whole and changed the right lines.
The other two trials looked elsewhere and failed (labelled `fault_localization_miss`), so the
bug was **not** solved.

Both jinja2 fixes date from before the model's training cutoff, so the model may have seen them.
A byte-identical patch does not prove memory (the right fix can be short and obvious), but it is
the kind of result that makes pre-cutoff bugs look easier than they are. In the second study,
bugs fixed after the cutoff were solved less often by both pipelines: 4 of 9, against 13 or 14
of 19 before it ([`RESULTS_B2.md`](RESULTS_B2.md)). Library, age and difficulty are mixed
together in that split, so it is a warning, not a measurement.

---

## Failure 1: jinja2-2026, the deciding fact was not in the report

**Library:** Jinja (Pallets, BSD-3-Clause). Fixed upstream on 2024-12-19. Kind: `library_raise`.

**The bug.** `copy.deepcopy` of a `ChainableUndefined` (Jinja's placeholder for a missing value)
fails. While copying, Python probes the object for special methods such as `__deepcopy__`. The
class answers every attribute lookup with itself instead of saying "no such attribute", so the
probe goes wrong and ends in Jinja's undefined-value error.

**The crash report** (the whole of [`jinja2-2026.json`](../benchmark/payloads/jinja2-2026.json)'s
stack: one frame):

```text
TemplateRuntimeError: a hint

  src/jinja2/runtime.py, line 859, in _fail_with_undefined_error
        raise self._undefined_exception(self._undefined_message)
    args   = ({},)
    kwargs = {}
    self   = Undefined
```

The report never mentions `deepcopy` or `ChainableUndefined`. The object's text form reads
`Undefined` although it is a `ChainableUndefined`, and the frame that called it is not shown.

**What B2 did.** Every trial asked for more files (filters, compiler, tests and sandbox
modules; `compiler.py` was too large to show whole) and found nothing to change there. Two of
three trials submitted **no patch at all**. Trial 2's first reply (excerpt):

> I could not find a library defect behind this crash, so I am not proposing an edit.

After the harness asked for its best fix anyway, it offered a one-word change and said what it
was:

> The edit below is only a small hardening, not a real fix.

**The crash check** (trial 2, second attempt; model-written):

```python
def test_crash():
    u = Undefined(hint="a hint", exc=TemplateRuntimeError)
    u({})
```

It raises the reported error on the buggy code, so it counted as reproducing it. But it
reproduces the error *message*, not the bug: calling an undefined value is supposed to raise.
In all three trials the first check did not reproduce the crash at all.

**The patch** (trial 2; Jinja code, BSD-3-Clause):

```diff
-        raise self._undefined_exception(self._undefined_message)
+        raise self._undefined_exception(self._undefined_message) from None
```

The check still failed with this patch, and it was submitted as the best attempt left.

**The maintainers' fix** makes both `Undefined.__getattr__` and `ChainableUndefined.__getattr__`
raise `AttributeError` for names that look like special methods (`__x__`), so Python's copy
protocol works again. It touches `runtime.py` in three places.

**The grader's verdict.** Trial 2: incorrect (the oracle
`test_undefined_deepcopy[ChainableUndefined]` still fails). Trials 1 and 3: no patch, labelled
`syntax_or_import_error`, the label for "no usable patch came out". B failed all 3 trials too.

**The audit notes.**

- `state_deficit.yaml`: **State Deficit**, the only one of 28 bugs in the second study. "The
  report has one frame [...] The deepcopy call that probed a dunder method through __getattr__ is
  not shown. Borderline: the dict argument hints at a deepcopy memo." By the spec's rule, trial 2
  is relabelled from `incorrect_patch` to `state_deficit` (B: 3 trials relabelled).
- `incorrect_sample.yaml`, jinja2-2026/B2/2: `not_a_fix`. "Adds `from None` to the undefined
  error; it is still raised."

**What it teaches.**

- **A crash report can lack the one fact that decides the fix**, and no amount of source code
  supplies it. The first study saw the same thing more often (7 of 30 bugs; 9 of B's 22 failed
  trials).
- The model's crash check cannot help here: it can only test the story it has guessed.
- The model said plainly when it had no fix. For a tool that opens pull requests, "I could not
  find a defect" is a better answer than a confident wrong patch, and the harness's request for a
  best fix turned that honest answer into a submitted non-fix.

---

## Failure 2: tomlkit-698, passed its own check, failed the maintainers' tests

**Library:** tomlkit (python-poetry, MIT). Fixed upstream on 2026-11-05, after the model's
training cutoff. Kind: `python_failure` (Python itself raised the error).

**The bug.** tomlkit lets users register their own encoders. It passes two extra keyword
arguments, `_parent` and `_sort_keys`, to any encoder whose signature mentions `_parent` or takes
`**kwargs`. An encoder whose *first* parameter is itself named `_parent` then receives that name
twice, and Python raises `TypeError`.

**The crash report** (excerpt of [`tomlkit-698.json`](../benchmark/payloads/tomlkit-698.json);
one frame):

```text
TypeError: test_bound_primary_keyword_name_does_not_receive_context_twice.<locals>.encode() got multiple values for argument '_parent'

  tomlkit/items.py, line 231, in item
        rv = encoder(value, _parent=_parent, _sort_keys=_sort_keys)  # type: ignore[call-arg]
    sig     = <Signature (_parent: 'Any', **kwargs: 'Any') -> 'Item'>
    _parent = {}
    _sort_keys = True
```

(The function name in the message comes from the maintainers' test, because the synthetic
report is made by running that test on the buggy code. A real report would show the user's own
function. The test's body stays hidden.)

This report holds everything needed. The audit marks it as no State Deficit: "The encoder and
the context values are in the frame variables; its signature is in the error message."

**What B2 did.** All three trials found the right line without asking for files, and every
crash check reproduced the crash and then passed with the patch. The three patches differ:

- **Trial 1** passes each extra argument only by a name the encoder accepts, and never to the
  name the value already fills. Graded **correct**; it also passes the maintainers' three other
  new tests for this bug (`benchmark/results/b2-extra.json`).
- **Trial 2** asks Python whether the full call would fit the signature, and if not, calls the
  encoder with the value alone (Python is in the excerpt below).
- **Trial 3** skips the extra arguments when the first parameter is named `_parent` or
  `_sort_keys`.

**The crash check** (trial 2, first of three tests; model-written):

```python
def test_crash():
    ...
        def encode(_parent, **kwargs):
            return tomlkit.item("x")

        items.CUSTOM_ENCODERS.append(encode)
        rv = items.item(object(), _parent={}, _sort_keys=True)
        assert isinstance(rv, Item)
```

**The patch** (trial 2, core lines; tomlkit code, MIT):

```diff
-                if "_parent" in sig.parameters or any(
-                    p.kind == p.VAR_KEYWORD for p in sig.parameters.values()
-                ):
+                try:
+                    sig.bind(value, _parent=_parent, _sort_keys=_sort_keys)
+                except TypeError:
+                    accepts_context = False
+                else:
+                    accepts_context = True
+                if accepts_context:
```

**The maintainers' fix** builds the keyword arguments one by one: each of `_parent` and
`_sort_keys` is passed if the encoder accepts that name (or takes `**kwargs`) and it is not the
name the value already fills.

**The grader's verdict.**

- Trial 2: **incorrect** (`incorrect_patch`). Five of the maintainers' crash tests fail, for
  example `test_individual_keyword_context[True-_parent]` and
  `test_partial_encoder_with_context_subset`.
- Trial 3: **incorrect** (`regression_failure`). The same five fail, and it also breaks a
  test that exists only in the maintainers' fix commit, so nothing at agent time could have
  seen it ([`DECISIONS.md`](DECISIONS.md), 2026-11-16, Phase 5c).

**The audit note** (`incorrect_sample.yaml`, tomlkit-698/B2/2): `not_a_fix`. "Passes the context
only when the encoder accepts both keywords, so an encoder that accepts one of them gets neither;
narrows what the encoder asked for." Trial 1's note (`correct.yaml`): `ok`, `root_cause`, "Same
approach as the maintainers' fix."

**What it teaches.**

- **A model's own check is a weak oracle.** It tests the case the model thought of, here the
  crash itself. In the whole study, 17 B2 patches passed their own usable check and were still
  graded incorrect.
- Both failed patches remove the crash by doing *less*. Trial 2 (read in the audit) gives an
  encoder that accepts one of the two names neither of them. Trial 3 skips both whenever the
  first parameter has one of their names, so an encoder like `encode(_parent, **kwargs)` no
  longer gets `_sort_keys` either. The fix rules in B2's prompt say to keep what the caller asked
  for, and they did not prevent it.
- Picking the best of several patches would not have helped: the only signal available at agent
  time, the model's own check, passed for the good patch and the bad ones alike. Phase 5c tried
  two other changes on this bug and others; on tomlkit-698 all three new trials failed on the
  same hidden test, and the changes were not adopted ([`DECISIONS.md`](DECISIONS.md)).

---

## What the four cases say together

- **Seeing the right code matters most.** werkzeug-3110 flipped when the model could ask for a
  file; jinja2-1702's one correct trial was the one that asked for the right file.
- **What the report does not say cannot be fixed** (jinja2-2026). A crash report is evidence,
  not the whole story.
- **"Passes its own test" is not "correct"** (tomlkit-698). The maintainers' hidden tests and a
  human reviewer remain the real check.
- **Older bugs may be remembered** (jinja2-1702): successes on pre-cutoff bugs say less than they
  seem to.

The longer story, with every number and its confidence interval, is in
[`WRITEUP.md`](WRITEUP.md).
