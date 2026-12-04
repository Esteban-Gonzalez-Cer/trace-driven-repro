"""A Sentry-compatible receiver: the demo app's Sentry SDK sends its crash reports here.

The app's DSN is `http://<DEMO_INGEST_KEY>@<host>:<port>/1`. The SDK posts an *envelope* (a
header line, then items, each a header line and a payload) to `/api/1/envelope/`; older SDKs post
a bare event to `/api/1/store/`. What a request must pass, in order:

1. **From an allowed client.** Loopback only, unless the caller widens it for Docker (S8).
2. **The right project and size.** Project `1`; at most 1 MB as sent, and again after gzip is
   undone, read in pieces so a small "zip bomb" cannot grow past the cap.
3. **The right key.** `sentry_key` in `X-Sentry-Auth` (or the query) equals `DEMO_INGEST_KEY`,
   compared in constant time.
4. **A well-formed envelope.** Only `event` items are read; sessions, client reports and the
   rest are skipped unread. At most `per_minute` events a minute (then 429, which the SDK honors).

Each event goes to `receive` (the incident manager), which converts and checks it.
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
import time
import zlib
from collections import deque
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from tracerepro.live.server import LOOPBACK

log = logging.getLogger(__name__)

INGEST_KEY = "DEMO_INGEST_KEY"
MIN_KEY = 32
PROJECT = "1"
MAX_BYTES = 1024 * 1024
MAX_ITEMS = 50
PER_MINUTE = 60

Receive = Callable[[dict[str, Any]], str]


class EnvelopeError(ValueError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def sentry_key(auth_header: str | None, query_key: str | None) -> str | None:
    """The `sentry_key` of `X-Sentry-Auth: Sentry sentry_key=..., sentry_version=7, ...`."""
    if auth_header:
        scheme, _, rest = auth_header.strip().partition(" ")
        if scheme.lower() == "sentry":
            for part in rest.split(","):
                name, _, value = part.strip().partition("=")
                if name == "sentry_key":
                    return value.strip()
    return query_key


def decode_body(raw: bytes, encoding: str | None) -> bytes:
    """The body with its content encoding undone, never more than `MAX_BYTES`."""
    encoding = (encoding or "identity").strip().lower()
    if encoding == "identity":
        return raw
    if encoding not in ("gzip", "deflate"):
        raise EnvelopeError(415, f"content encoding {encoding[:20]!r} is not accepted")
    inflater = zlib.decompressobj(wbits=47 if encoding == "gzip" else 15)
    try:
        out = inflater.decompress(raw, MAX_BYTES + 1)
    except zlib.error:
        raise EnvelopeError(400, "the body does not decompress") from None
    if len(out) > MAX_BYTES or inflater.unconsumed_tail:
        raise EnvelopeError(413, f"at most {MAX_BYTES} bytes once decompressed")
    return out


def _json_line(data: bytes, where: str) -> dict[str, Any]:
    try:
        value = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise EnvelopeError(400, f"{where} is not JSON") from None
    if not isinstance(value, dict):
        raise EnvelopeError(400, f"{where} is not an object")
    return value


def event_items(body: bytes) -> list[dict[str, Any]]:
    """The `event` payloads of an envelope; other item types are skipped without parsing."""
    head, _, rest = body.partition(b"\n")
    _json_line(head, "the envelope header")
    events: list[dict[str, Any]] = []
    for n in range(MAX_ITEMS + 1):
        if not rest.strip():
            return events
        if n == MAX_ITEMS:
            raise EnvelopeError(400, f"more than {MAX_ITEMS} items")
        line, _, rest = rest.partition(b"\n")
        header = _json_line(line, "an item header")
        length = header.get("length")
        if length is None:
            payload, _, rest = rest.partition(b"\n")
        elif isinstance(length, int) and not isinstance(length, bool) and 0 <= length <= len(rest):
            payload, rest = rest[:length], rest[length:]
            rest = rest.removeprefix(b"\n")
        else:
            raise EnvelopeError(400, "an item length is wrong")
        if header.get("type") == "event":
            events.append(_json_line(payload, "an event"))
    return events


class RateLimit:
    """At most `limit` events in any 60 seconds."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self._clock = clock
        self._seen: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = self._clock()
            while self._seen and now - self._seen[0] >= 60:
                self._seen.popleft()
            if len(self._seen) >= self.limit:
                return False
            self._seen.append(now)
            return True


async def _read_capped(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise EnvelopeError(413, f"at most {MAX_BYTES} bytes")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise EnvelopeError(413, f"at most {MAX_BYTES} bytes")
    return bytes(body)


def create_ingest_app(
    receive: Receive,
    key: str,
    *,
    clients: frozenset[str] = LOOPBACK,
    per_minute: int = PER_MINUTE,
    project: str = PROJECT,
) -> FastAPI:
    if len(key) < MIN_KEY:
        raise ValueError(f"the ingest key needs at least {MIN_KEY} characters")
    limit = RateLimit(per_minute)
    expected = project
    app = FastAPI(title="trace-driven-repro ingest", docs_url=None, redoc_url=None,
                  openapi_url=None)  # fmt: skip

    @app.middleware("http")
    async def allowed_clients(request: Request, call_next: Any) -> Any:
        host = request.client.host if request.client else None
        if host not in clients:
            return JSONResponse({"detail": "not an allowed client"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(EnvelopeError)
    async def envelope_error(request: Request, exc: EnvelopeError) -> JSONResponse:
        headers = {"Retry-After": "60"} if exc.status == 429 else None
        return JSONResponse({"detail": exc.detail}, status_code=exc.status, headers=headers)

    async def intake(request: Request, project: str, envelope: bool) -> dict[str, Any]:
        if project != expected:
            raise HTTPException(404, "no such project")
        raw = await _read_capped(request)
        given = sentry_key(request.headers.get("x-sentry-auth"),
                           request.query_params.get("sentry_key"))  # fmt: skip
        if not given or not hmac.compare_digest(given.encode(), key.encode()):
            raise EnvelopeError(401, "bad or missing key")
        body = decode_body(raw, request.headers.get("content-encoding"))
        events = event_items(body) if envelope else [_json_line(body, "the event")]
        ids = []
        for event in events:
            if not limit.allow():
                raise EnvelopeError(429, "too many events; try again in a minute")
            try:
                outcome = await run_in_threadpool(receive, event)
            except Exception as exc:  # the store is down, say: report it, keep serving
                log.error("ingest failed: %s", type(exc).__name__)
                raise EnvelopeError(503, "the event could not be stored") from None
            log.info("event %s: %s", str(event.get("event_id", "?"))[:32], outcome)
            ids.append(event.get("event_id"))
        return {"id": ids[0] if ids else None}

    @app.post("/api/{project}/envelope/")
    async def envelope(project: str, request: Request) -> dict[str, Any]:
        return await intake(request, project, envelope=True)

    @app.post("/api/{project}/store/")
    async def store(project: str, request: Request) -> dict[str, Any]:
        return await intake(request, project, envelope=False)

    return app
