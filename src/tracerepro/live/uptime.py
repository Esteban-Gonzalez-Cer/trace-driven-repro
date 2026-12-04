"""The demo app's health, checked every few seconds and written to `uptime_checks`.

The app must answer `GET /health` with HTTP 200 and `{"ok": true}`. The URL is loopback only:
the app's container publishes its port on 127.0.0.1, and the monitor never probes anything else.
"""

from __future__ import annotations

import logging
import threading
import time
from urllib.parse import urlsplit

import httpx

from tracerepro.live.store import Store

log = logging.getLogger(__name__)

INTERVAL = 10.0
TIMEOUT = 3.0
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def check_health_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS or parts.path != "/health":
        raise ValueError("the health URL must be http://127.0.0.1:<port>/health")
    return url


class UptimeMonitor:
    def __init__(
        self,
        store: Store,
        url: str,
        project_id: int,
        *,
        interval: float = INTERVAL,
        timeout: float = TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.store = store
        self.url = check_health_url(url)
        self.project_id = project_id
        self.interval = interval
        self._http = httpx.Client(timeout=timeout, follow_redirects=False, transport=transport)
        self.last_ok: bool | None = None

    def check_once(self) -> bool:
        started = time.monotonic()
        status: int | None = None
        error: str | None = None
        try:
            reply = self._http.get(self.url)
            status = reply.status_code
            body = reply.json() if reply.headers.get("content-type", "").startswith(
                "application/json") else None  # fmt: skip
            ok = status == 200 and isinstance(body, dict) and body.get("ok") is True
            if not ok:
                error = f"HTTP {status}" if status != 200 else "the reply does not say ok"
        except (httpx.HTTPError, ValueError) as exc:
            ok, error = False, type(exc).__name__
        latency = round((time.monotonic() - started) * 1000)
        try:
            self.store.add_uptime_check(self.project_id, ok, status, latency if status else None,
                                        error)  # fmt: skip
        except Exception as exc:  # the store being down must not stop the monitor
            log.error("uptime: could not store the check: %s", type(exc).__name__)
        if ok != self.last_ok:
            log.info("uptime: the app is %s", "up" if ok else f"down ({error})")
        self.last_ok = ok
        return ok

    def run(self, stop: threading.Event) -> None:
        while True:
            self.check_once()
            if stop.wait(self.interval):
                return
