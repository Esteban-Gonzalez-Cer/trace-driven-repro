"""Apps' health, checked every few seconds and written to `uptime_checks`.

Two monitors:

- `UptimeMonitor`, for an app on this Mac (`--health-url`): loopback only; the app must answer
  `GET /health` with HTTP 200 and `{"ok": true}`.
- `PublicUptime` (C4), for every ready project's deployed server: `GET https://<host><health
  path>`, where any 2xx means up. Because the address comes from the dashboard, the check can
  never be turned against private machines: https and port 443 only; the host name is resolved
  here and every address it has must be public (no private, loopback, link-local, shared,
  reserved or multicast range, so no cloud metadata address either); the connection goes to the
  checked address, with the host name for TLS (certificate checked); no redirects; a 3-second
  timeout; at most 64 KB read.
"""

from __future__ import annotations

import http.client
import ipaddress
import logging
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from tracerepro.live.store import Project, Store

log = logging.getLogger(__name__)

INTERVAL = 10.0
TIMEOUT = 3.0
READ_LIMIT = 65_536
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_HOST = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,199}")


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


class UnsafeAddress(ValueError):
    """The server's address is not a public https host (or resolves to a non-public address)."""


def public_target(url: str, path: str) -> tuple[str, str]:
    """(host, path) of a project's server, refused unless https on a plain public host name."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or parts.port is not None
        or parts.username is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not _HOST.fullmatch(host)
        or host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa"))
    ):
        raise UnsafeAddress("the server must be https://<public host name>")
    if not _PATH.fullmatch(path) or ".." in path or "//" in path:
        raise UnsafeAddress("the health path must be a plain absolute path")
    return host, path


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


Resolver = Callable[[str], list[str]]


def resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to one already-checked address, with the host name for SNI and the certificate."""

    def __init__(self, host: str, address: str, timeout: float) -> None:
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]


def fetch_status(host: str, address: str, path: str, timeout: float) -> int:
    conn = _PinnedHTTPS(host, address, timeout)
    try:
        conn.request("GET", path, headers={"User-Agent": "tracerepro-uptime",
                                           "Accept": "*/*"})  # fmt: skip
        reply = conn.getresponse()
        reply.read(READ_LIMIT)
        return reply.status
    finally:
        conn.close()


class PublicUptime:
    """Checks every ready project's deployed server; `skip` names projects checked locally."""

    def __init__(
        self,
        store: Store,
        *,
        interval: float = INTERVAL,
        timeout: float = TIMEOUT,
        resolver: Resolver = resolve,
        fetch: Callable[[str, str, str, float], int] = fetch_status,
        skip: frozenset[int] = frozenset(),
    ) -> None:
        self.store = store
        self.interval = interval
        self.timeout = timeout
        self._resolve = resolver
        self._fetch = fetch
        self.skip = skip
        self.last_ok: dict[int, bool] = {}

    def check(self, project: Project) -> tuple[bool, int | None, str | None]:
        """(up, HTTP status, why not) for one project; never raises."""
        try:
            host, path = public_target(project.public_url, project.health_path)
            addresses = self._resolve(host)
            if not addresses:
                return False, None, "the host name does not resolve"
            if not all(is_public(a) for a in addresses):
                return False, None, "the host name resolves to a non-public address"
            status = self._fetch(host, addresses[0], path, self.timeout)
        except UnsafeAddress as exc:
            return False, None, str(exc)
        except ssl.SSLError:
            return False, None, "the TLS certificate was refused"
        except (OSError, http.client.HTTPException, ValueError) as exc:
            return False, None, type(exc).__name__
        if 200 <= status < 300:
            return True, status, None
        return False, status, f"HTTP {status}"

    def check_once(self) -> None:
        for project in self.store.projects(status="ready"):
            if project.id in self.skip:
                continue
            started = time.monotonic()
            ok, status, error = self.check(project)
            latency = round((time.monotonic() - started) * 1000) if status else None
            try:
                self.store.add_uptime_check(project.id, ok, status, latency, error)
            except Exception as exc:  # the store being down must not stop the monitor
                log.error("uptime: could not store the check: %s", type(exc).__name__)
            if ok != self.last_ok.get(project.id):
                log.info("uptime: project %s is %s", project.id, "up" if ok else f"down ({error})")
            self.last_ok[project.id] = ok

    def run(self, stop: threading.Event) -> None:
        while True:
            try:
                self.check_once()
            except Exception as exc:
                log.error("uptime: %s", type(exc).__name__)
            if stop.wait(self.interval):
                return
