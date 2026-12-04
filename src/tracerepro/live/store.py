"""Where the live demo's backend writes what the dashboard shows (the S2 schema).

`SupabaseStore` talks to the project's REST API with the secret key, which is read from `.env`
and sent only to the project's own HTTPS address, in the `apikey` header (never as a Bearer
token, as Supabase asks for its non-JWT keys), never across a redirect, and never into a log or
an error message. `MemoryStore` keeps the same rows in memory, for tests and for running without
Supabase.

The rows and their limits are defined in `supabase/migrations/`; the backend writes with the
service role, which bypasses row-level security, so every value is cut to the column's limit here.
"""

from __future__ import annotations

import copy
import itertools
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from tracerepro.live.env_file import ENV_FILE, read_env_file, require

URL_KEY = "SUPABASE_URL"
SECRET_KEY = "SUPABASE_SECRET_KEY"
_PROJECT_HOST = re.compile(r"[a-z0-9]{8,40}\.supabase\.co")
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}  # `supabase start` (the local stack, port 54321)
_STEP = re.compile(r"[a-z][a-z0-9_]{0,39}")
EVENT_STATES = {"started", "succeeded", "failed", "skipped", "info"}
INCIDENT_STATUSES = {"new", "fixing", "fixed_preview", "pr_opened", "not_fixed"}
JOB_STATES = {"queued", "running", "succeeded", "failed", "cancelled"}
COMMANDS = {"traffic_start", "traffic_stop", "retry_fix"}


class StoreError(RuntimeError):
    """A write or read the store refused or could not do (the key never appears in it)."""


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class Incident:
    id: int
    fingerprint: str
    status: str
    event_count: int
    release_sha: str | None


@dataclass(frozen=True)
class Command:
    id: int
    name: str
    args: dict[str, Any]
    requested_by: str | None
    created_at: str


class Store(Protocol):
    def find_incident(self, fingerprint: str) -> Incident | None: ...
    def get_incident(self, incident_id: int) -> Incident | None: ...
    def create_incident(self, row: dict[str, Any]) -> Incident: ...
    def update_incident(self, incident_id: int, fields: dict[str, Any]) -> None: ...
    def add_event(
        self, incident_id: int, step: str, state: str, message: str = "",
        details: dict[str, Any] | None = None,
    ) -> None: ...  # fmt: skip
    def create_fix_job(self, incident_id: int) -> int: ...
    def update_fix_job(self, job_id: int, fields: dict[str, Any]) -> None: ...
    def fix_jobs_since(self, since: str) -> int: ...
    def add_uptime_check(
        self, ok: bool, status_code: int | None, latency_ms: int | None, error: str | None
    ) -> None: ...
    def pending_commands(self, limit: int = 20) -> list[Command]: ...
    def finish_command(self, command_id: int, result: str) -> None: ...


def event_row(
    incident_id: int, step: str, state: str, message: str, details: dict[str, Any] | None
) -> dict[str, Any]:
    if not _STEP.fullmatch(step) or state not in EVENT_STATES:
        raise StoreError(f"bad timeline step {step[:40]!r} or state {state[:20]!r}")
    return {
        "incident_id": incident_id,
        "step": step,
        "state": state,
        "message": message[:2000],
        "details": details or {},
    }


def _incident(row: dict[str, Any]) -> Incident:
    return Incident(
        int(row["id"]), row["fingerprint"], row["status"], int(row["event_count"]),
        row.get("release_sha"),
    )  # fmt: skip


def _check_fields(fields: dict[str, Any], allowed: set[str]) -> None:
    unknown = set(fields) - allowed
    if unknown:
        raise StoreError(f"unknown fields {sorted(unknown)}")
    if "status" in fields and fields["status"] not in INCIDENT_STATUSES:
        raise StoreError("bad incident status")
    if "state" in fields and fields["state"] not in JOB_STATES:
        raise StoreError("bad job state")


INCIDENT_FIELDS = {"status", "event_count", "last_seen", "pr_url", "message"}
JOB_FIELDS = {"state", "tokens", "attempts", "diff", "crash_check", "explanation",
              "replay_result", "started_at", "finished_at"}  # fmt: skip


class MemoryStore:
    """The same tables in memory; thread-safe."""

    def __init__(self) -> None:
        self.incidents: dict[int, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.jobs: dict[int, dict[str, Any]] = {}
        self.uptime: list[dict[str, Any]] = []
        self.commands: dict[int, dict[str, Any]] = {}
        self._ids: dict[str, itertools.count[int]] = {}
        self._lock = threading.Lock()

    def _next(self, table: str) -> int:
        """Each table numbers its rows from 1, as an identity column does."""
        return next(self._ids.setdefault(table, itertools.count(1)))

    def find_incident(self, fingerprint: str) -> Incident | None:
        with self._lock:
            row = next(
                (r for r in self.incidents.values() if r["fingerprint"] == fingerprint), None
            )
            return _incident(row) if row else None

    def get_incident(self, incident_id: int) -> Incident | None:
        with self._lock:
            row = self.incidents.get(incident_id)
            return _incident(row) if row else None

    def create_incident(self, row: dict[str, Any]) -> Incident:
        with self._lock:
            if any(r["fingerprint"] == row["fingerprint"] for r in self.incidents.values()):
                raise StoreError("duplicate fingerprint")
            new = {"status": "new", "event_count": 1, "first_seen": now_iso(),
                   "last_seen": now_iso(), "release_sha": None, **copy.deepcopy(row),
                   "id": self._next("incidents")}  # fmt: skip
            self.incidents[new["id"]] = new
            return _incident(new)

    def update_incident(self, incident_id: int, fields: dict[str, Any]) -> None:
        _check_fields(fields, INCIDENT_FIELDS)
        with self._lock:
            self.incidents[incident_id].update(copy.deepcopy(fields))

    def add_event(
        self, incident_id: int, step: str, state: str, message: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:  # fmt: skip
        row = event_row(incident_id, step, state, message, details)
        with self._lock:
            self.events.append({**copy.deepcopy(row), "created_at": now_iso()})

    def create_fix_job(self, incident_id: int) -> int:
        with self._lock:
            job_id = self._next("fix_jobs")
            self.jobs[job_id] = {"id": job_id, "incident_id": incident_id, "state": "queued",
                                 "created_at": now_iso()}  # fmt: skip
            return job_id

    def update_fix_job(self, job_id: int, fields: dict[str, Any]) -> None:
        _check_fields(fields, JOB_FIELDS)
        with self._lock:
            self.jobs[job_id].update(copy.deepcopy(fields))

    def fix_jobs_since(self, since: str) -> int:
        with self._lock:
            return sum(1 for j in self.jobs.values() if j["created_at"] >= since)

    def add_uptime_check(
        self, ok: bool, status_code: int | None, latency_ms: int | None, error: str | None
    ) -> None:
        with self._lock:
            self.uptime.append({"ok": ok, "status_code": status_code, "latency_ms": latency_ms,
                                "error": error, "checked_at": now_iso()})  # fmt: skip

    def add_command(self, name: str, args: dict[str, Any] | None = None, who: str | None = None,
                    created_at: str | None = None) -> int:  # fmt: skip
        """What the dashboard does (tests only: the backend never creates commands)."""
        with self._lock:
            cid = self._next("commands")
            self.commands[cid] = {"id": cid, "name": name, "args": args or {}, "requested_by": who,
                                  "created_at": created_at or now_iso(), "handled_at": None,
                                  "result": None}  # fmt: skip
            return cid

    def pending_commands(self, limit: int = 20) -> list[Command]:
        with self._lock:
            rows = [r for r in self.commands.values() if r["handled_at"] is None]
            return [_command(r) for r in sorted(rows, key=lambda r: r["created_at"])[:limit]]

    def finish_command(self, command_id: int, result: str) -> None:
        with self._lock:
            self.commands[command_id].update(handled_at=now_iso(), result=result[:2000])


def _command(row: dict[str, Any]) -> Command:
    args = row.get("args")
    return Command(int(row["id"]), str(row["name"]), args if isinstance(args, dict) else {},
                   row.get("requested_by"), str(row["created_at"]))  # fmt: skip


def check_project_url(url: str) -> str:
    """The project's REST base: https://<ref>.supabase.co, or the local stack over loopback."""
    parts = urlsplit(url.strip())
    host = parts.hostname or ""
    if parts.username or parts.password or parts.query or parts.fragment:
        raise StoreError("SUPABASE_URL must be a bare project address")
    if parts.path not in ("", "/"):
        raise StoreError("SUPABASE_URL must be a bare project address")
    if parts.scheme == "https" and _PROJECT_HOST.fullmatch(host) and parts.port is None:
        return f"https://{host}/rest/v1"
    if parts.scheme == "http" and host in _LOCAL_HOSTS:
        return f"http://{host}:{parts.port or 54321}/rest/v1"
    raise StoreError("SUPABASE_URL must be https://<project-ref>.supabase.co (or the local stack)")


class SupabaseStore:
    """The S2 tables through Supabase's REST API (PostgREST), as the service role."""

    def __init__(self, url: str, secret: str, *, transport: httpx.BaseTransport | None = None,
                 timeout: float = 10.0) -> None:  # fmt: skip
        if not secret.startswith("sb_secret_") or len(secret) < 20:
            raise StoreError(f"{SECRET_KEY} must be a secret key (sb_secret_...)")
        self._secret = secret
        self.base = check_project_url(url)
        self._http = httpx.Client(
            base_url=self.base,
            headers={"apikey": secret, "User-Agent": "tracerepro-live"},
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    @classmethod
    def from_env_file(cls, path: Any = ENV_FILE) -> SupabaseStore:
        values = read_env_file({URL_KEY, SECRET_KEY}, path)
        return cls(require(values, URL_KEY), require(values, SECRET_KEY, min_length=20))

    def _scrub(self, text: str) -> str:
        return text.replace(self._secret, "<secret>")

    def _call(self, method: str, table: str, *, params: dict[str, str] | None = None,
              body: Any = None, prefer: str | None = None) -> Any:  # fmt: skip
        headers = {"Prefer": prefer} if prefer else {}
        try:
            reply = self._http.request(method, f"/{table}", params=params, json=body,
                                       headers=headers)  # fmt: skip
        except httpx.HTTPError as exc:
            raise StoreError(f"{table}: {type(exc).__name__}") from None
        if reply.status_code >= 300:
            detail = self._scrub(reply.text)[:200]
            raise StoreError(f"{method} {table}: HTTP {reply.status_code}: {detail}")
        return reply.json() if reply.content else None

    def _one(self, rows: Any) -> dict[str, Any] | None:
        if not isinstance(rows, list):
            raise StoreError("unexpected reply")
        return rows[0] if rows else None

    def find_incident(self, fingerprint: str) -> Incident | None:
        row = self._one(self._call("GET", "incidents", params={
            "select": "id,fingerprint,status,event_count,release_sha",
            "fingerprint": f"eq.{fingerprint}", "limit": "1"}))  # fmt: skip
        return _incident(row) if row else None

    def get_incident(self, incident_id: int) -> Incident | None:
        row = self._one(self._call("GET", "incidents", params={
            "select": "id,fingerprint,status,event_count,release_sha",
            "id": f"eq.{int(incident_id)}"}))  # fmt: skip
        return _incident(row) if row else None

    def create_incident(self, row: dict[str, Any]) -> Incident:
        created = self._one(self._call("POST", "incidents", body=row,
                                       prefer="return=representation"))  # fmt: skip
        if created is None:
            raise StoreError("the incident was not created")
        return _incident(created)

    def update_incident(self, incident_id: int, fields: dict[str, Any]) -> None:
        _check_fields(fields, INCIDENT_FIELDS)
        self._call("PATCH", "incidents", params={"id": f"eq.{int(incident_id)}"}, body=fields,
                   prefer="return=minimal")  # fmt: skip

    def add_event(
        self, incident_id: int, step: str, state: str, message: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:  # fmt: skip
        self._call("POST", "incident_events", prefer="return=minimal",
                   body=event_row(incident_id, step, state, message, details))  # fmt: skip

    def create_fix_job(self, incident_id: int) -> int:
        created = self._one(self._call("POST", "fix_jobs", body={"incident_id": incident_id},
                                       prefer="return=representation"))  # fmt: skip
        if created is None:
            raise StoreError("the fix job was not created")
        return int(created["id"])

    def update_fix_job(self, job_id: int, fields: dict[str, Any]) -> None:
        _check_fields(fields, JOB_FIELDS)
        self._call("PATCH", "fix_jobs", params={"id": f"eq.{int(job_id)}"}, body=fields,
                   prefer="return=minimal")  # fmt: skip

    def fix_jobs_since(self, since: str) -> int:
        rows = self._call("GET", "fix_jobs", params={
            "select": "id", "created_at": f"gte.{since}", "limit": "1000"})  # fmt: skip
        return len(rows) if isinstance(rows, list) else 0

    def add_uptime_check(
        self, ok: bool, status_code: int | None, latency_ms: int | None, error: str | None
    ) -> None:
        self._call("POST", "uptime_checks", prefer="return=minimal", body={
            "ok": ok, "status_code": status_code, "latency_ms": latency_ms,
            "error": error[:500] if error else None})  # fmt: skip

    def pending_commands(self, limit: int = 20) -> list[Command]:
        rows = self._call("GET", "commands", params={
            "select": "id,name,args,requested_by,created_at", "handled_at": "is.null",
            "order": "created_at.asc", "limit": str(int(limit))})  # fmt: skip
        return [_command(r) for r in rows] if isinstance(rows, list) else []

    def finish_command(self, command_id: int, result: str) -> None:
        self._call("PATCH", "commands", params={"id": f"eq.{int(command_id)}"},
                   body={"handled_at": now_iso(), "result": result[:2000]},
                   prefer="return=minimal")  # fmt: skip
