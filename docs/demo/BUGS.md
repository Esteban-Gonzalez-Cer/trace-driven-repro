# Bookstore demo: the answer key

The live demo's target is our own app, [bookstore-demo](https://github.com/Esteban-Gonzalez-Cer/bookstore-demo)
(first commit `e68b429`). We planted six bugs in it, with Claude's help, and Pipeline B2 is then
asked to fix them. **This file is the only place that lists them.** The app's code, tests, README
and commit messages carry no hints, so the model sees what a real crash report gives it and
nothing more. Do not copy anything from this file into the bookstore repo, and do not show it to
the model.

**What the demo can and cannot show.** We wrote the bugs, and the same family of model fixes
them, so the demo proves nothing about how often the pipeline fixes real bugs. That is what
Studies 1 and 2 measured. The demo shows the plumbing: a real crash report reaches the backend,
and a tested fix becomes a draft pull request that a person reviews.

## The six bugs

Line numbers are at `e68b429`. Each bug is reached through a normal request, and none is
covered by the app's own tests (29, all passing).

| # | Where | What triggers it | Crash | A correct fix |
|---|---|---|---|---|
| 1 | `bookstore/catalog.py:36`, `page_of` | `GET /books?page=9&size=5`, or a genre with no books (`?genre=poetry`) | `IndexError: list index out of range` | `last_title` is `None` when the page is empty |
| 2 | `bookstore/search.py:23`, `score` | `GET /search?q=northern`: book 8, *Northern Lights*, has no subtitle | `AttributeError: 'NoneType' object has no attribute 'lower'` | treat a missing subtitle as empty text |
| 3 | `bookstore/cart.py:38`, `summary` | `GET /carts/{id}` on an empty cart (new, or after removing its last book) | `ValueError: max() iterable argument is empty` | `priciest_book` is `None` for an empty cart |
| 4 | `bookstore/pricing.py:36`, `discount_for` | `POST /carts/{id}/discount` with `{"code": "welcome10"}` (lowercase) | `KeyError: 'welcome10'` | normalize the code (`strip().upper()`, as `is_known_code` does); ideally also store it normalized in `cart.py` |
| 5 | `bookstore/checkout.py:18` (`charge_amount`) and `:30` (`verify_charge`) | checkout of a discounted cart whose per-line rounding differs from the order's rounding, e.g. 2 × book 1 + 1 × book 2 with `BOOKWORM15` | `ValueError: charge 29.26 does not match order total 29.27` | charge the order total (round once, on the discounted subtotal), so both sides agree |
| 6 | `bookstore/orders.py:27`, `parse_since` | `GET /orders?since=2026-12-01T09:00:00` | `ValueError: unconverted data remains: T09:00:00` (innermost frame in the standard library; the in-app frame is `parse_since`) | accept ISO date-times (`datetime.fromisoformat`), with UTC for naive values |

Notes for reviewing the AI's fixes:

- **Bug 4 poisons the cart.** The raw code is stored before the crash, so a later `GET` of that
  cart or a checkout of it crashes the same way. A fix in `discount_for` alone cures all three.
- **Bug 5 is rare on purpose:** about 1 in 23 two-book discounted carts. A fix that removes
  `verify_charge`, or makes it tolerate a cent, hides the symptom; the right fix makes the two
  amounts agree. Treat a deleted check as a wrong fix.
- **Bug 6** must keep plain dates working (`since=2020-01-01` is in the app's tests).
- A fix that only wraps the crash in `try`/`except` and returns 500 or 400 for a valid request
  is wrong.

## Error reports

The app reports crashes with the official Sentry SDK (3.x), only when `SENTRY_DSN` is set. Before
sending, `bookstore/observability.py:scrub` keeps the request's method, URL, query string and JSON
body (needed for the replay), and keeps local variables and source lines **only in the app's own
frames**. It drops headers, cookies, the server environment, non-JSON bodies, breadcrumbs, the
user and `extra`. A check on 2026-12-04 found that without that last rule, framework frames'
variables carried the raw request, `Authorization` header and cookies included; a test in the app
now pins it.
