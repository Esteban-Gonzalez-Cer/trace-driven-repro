"""Incidents: received crashes grouped by fingerprint, and the queue of AI fixes.

- A crash whose fingerprint (exception type + innermost in-app file and function) is new opens
  an incident and queues one fix. A known fingerprint only counts: the incident's `event_count`
  and `last_seen` go up, and nothing else happens.
- Fixes run one at a time, in arrival order, on a single worker thread.
- At most `max_fixes_per_day` fixes are queued per UTC day, counted in the store, so a restart
  does not reset the cap. Past the cap, the incident stays `new` with a "skipped" timeline step.
  A fix that cannot run (no full release commit, the project not ready) is refused before it is
  counted, so made-up reports cannot use up the day's fixes.
- At most `MAX_NEW_INCIDENTS_PER_DAY` new incidents per project and UTC day; past that a report
  with a new fingerprint is dropped (and logged), so a flood of made-up crashes stays bounded.
  Only the last `MAX_CRASHES_IN_MEMORY` crashes are kept in memory; older ones are read back
  from disk.
- A failed fix is never retried by itself; a person can ask again from the dashboard
  (`retry_fix`), within the same cap.

The model's payload and the replay request are saved on this Mac only (`runs/live/incidents/`),
never in Supabase. The dashboard gets a short summary of the crash in the "detected" step.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tracerepro.live.jobs import LIVE_DIR, short_message
from tracerepro.live.sentry_event import Crash, EventRejected, Replay, convert
from tracerepro.live.store import Store, now_iso

log = logging.getLogger(__name__)

INCIDENT_DIR = LIVE_DIR / "incidents"
MAX_FIXES_PER_DAY = 10
MAX_NEW_INCIDENTS_PER_DAY = 50
MAX_CRASHES_IN_MEMORY = 100
FINAL = {"fixed_preview", "pr_opened", "not_fixed"}


@dataclass(frozen=True)
class FixTask:
    incident_id: int
    job_id: int
    crash: Crash
    folder: Path
    project_id: int = 0


# Runs one fix (S4): writes its own timeline steps to the store and returns the incident's final
# status, one of FINAL. Raising counts as "not_fixed".
Fixer = Callable[[FixTask, Store], str]


def start_of_day() -> str:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


class IncidentManager:
    def __init__(
        self,
        store: Store,
        fixer: Fixer | None = None,
        *,
        max_fixes_per_day: int = MAX_FIXES_PER_DAY,
        root: Path = INCIDENT_DIR,
        background: bool = True,
    ) -> None:
        self.store = store
        self.fixer = fixer
        self.max_fixes_per_day = max_fixes_per_day
        self.root = root
        self.rejected = 0
        self._background = background
        self.dropped = 0
        self._crashes: OrderedDict[int, Crash] = OrderedDict()
        self._queue: deque[FixTask] = deque()
        self._running: int | None = None
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None

    # -- intake ---------------------------------------------------------------------------------

    def receive(self, event: dict[str, Any], project_id: int) -> str:
        """One event for a project (from the receiver); returns what happened, for the log."""
        try:
            crash = convert(event)
        except EventRejected as exc:
            self.rejected += 1
            log.warning("event rejected: %s", str(exc)[:200])
            return "rejected"
        with self._lock:
            known = self.store.find_incident(project_id, crash.fingerprint)
            if known is not None:
                self.store.update_incident(
                    known.id, {"event_count": known.event_count + 1, "last_seen": now_iso()}
                )
                return f"incident {known.id}: seen again"
            if self.store.incidents_since(project_id, start_of_day()) >= MAX_NEW_INCIDENTS_PER_DAY:
                self.dropped += 1
                log.warning("project %d: over %d new incidents today; report dropped",
                            project_id, MAX_NEW_INCIDENTS_PER_DAY)  # fmt: skip
                return "dropped: too many new incidents today"
            incident = self.store.create_incident({
                "project_id": project_id,
                "fingerprint": crash.fingerprint,
                "exception_type": crash.exception_type,
                "message": crash.message[:4000],
                "file": crash.file,
                "function": crash.function,
                "release_sha": crash.release_sha,
            })  # fmt: skip
            self._crashes[incident.id] = crash
            while len(self._crashes) > MAX_CRASHES_IN_MEMORY:
                self._crashes.popitem(last=False)
        self._save(incident.id, crash)
        self.store.add_event(
            incident.id, "detected", "info",
            f"{crash.exception_type}: {crash.message}"[:300], crash.summary(),
        )  # fmt: skip
        self.request_fix(incident.id)
        return f"incident {incident.id}: new"

    def _save(self, incident_id: int, crash: Crash) -> None:
        folder = self.root / str(incident_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "payload.json").write_text(json.dumps(crash.payload, indent=2) + "\n")
        replay = crash.replay.to_dict() if crash.replay else None
        (folder / "replay.json").write_text(json.dumps(replay, indent=2) + "\n")

    def crash_of(self, incident_id: int) -> Crash | None:
        with self._lock:
            if incident_id in self._crashes:
                return self._crashes[incident_id]
        path = self.root / str(incident_id) / "payload.json"
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text())
            crash = convert(payload)  # a saved payload is already in shape; check it again
            replay = json.loads((path.parent / "replay.json").read_text())
        except (OSError, ValueError):
            return None
        if isinstance(replay, dict):
            crash = Crash(**{**crash.__dict__, "replay": Replay(**replay)})
        return crash

    # -- fixes ----------------------------------------------------------------------------------

    def request_fix(self, incident_id: int, who: str | None = None) -> str:
        """Queue a fix: automatically for a new incident, or on a person's `retry_fix`."""
        with self._lock:
            incident = self.store.get_incident(incident_id)
            if incident is None:
                return "no such incident"
            if incident_id == self._running or any(t.incident_id == incident_id
                                                   for t in self._queue):  # fmt: skip
                return "a fix for this incident is already queued or running"
            allowed = ("new",) if who is None else ("new", "not_fixed")
            if incident.status not in allowed:
                return f"the incident is {incident.status}: nothing to fix"
            crash = self.crash_of(incident_id)
            reason = None
            if self.fixer is None:
                reason = "fixing is not set up on this backend"
            elif crash is None:
                reason = "the crash report is not stored on this machine"
            elif crash.release_sha is None:
                reason = "the crash has no release commit, so there is no code to fix"
            elif len(crash.release_sha) != 40:
                reason = "the crash's release is not a full commit id, so its code cannot be found"
            elif (status := self._project_status(incident.project_id)) != "ready":
                reason = f"the project is {status}, not ready: fix its settings first"
            elif self.store.fix_jobs_since(start_of_day()) >= self.max_fixes_per_day:
                reason = f"the daily cap of {self.max_fixes_per_day} fixes is reached"
            if reason is not None or crash is None:
                self.store.add_event(incident_id, "fix", "skipped", reason or "")
                return f"skipped: {reason}"
            job_id = self.store.create_fix_job(incident_id)
            task = FixTask(incident_id, job_id, crash, self.root / str(incident_id) / str(job_id),
                           incident.project_id)  # fmt: skip
            self._queue.append(task)
            message = "queued" if who is None else "queued again on request"
            self.store.add_event(incident_id, "fix", "info", message,
                                 {"job": job_id, "requested_by": who})  # fmt: skip
        if self._background:
            self._ensure_worker()
            self._wake.set()
        else:
            self.drain()
        return f"queued as job {job_id}"

    def _project_status(self, project_id: int) -> str:
        project = self.store.get_project(project_id)
        return "deleted" if project is None else project.status

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._loop, name="fixes", daemon=True)
                self._worker.start()

    def _loop(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            self.drain()

    def drain(self) -> None:
        """Run the queued fixes, one at a time."""
        while True:
            with self._lock:
                if not self._queue:
                    return
                task = self._queue.popleft()
                self._running = task.incident_id
            try:
                self._run(task)
            finally:
                with self._lock:
                    self._running = None

    def _run(self, task: FixTask) -> None:
        store = self.store
        store.update_fix_job(task.job_id, {"state": "running", "started_at": now_iso()})
        store.update_incident(task.incident_id, {"status": "fixing"})
        store.add_event(task.incident_id, "fix", "started", "the AI fix started",
                        {"job": task.job_id})  # fmt: skip
        assert self.fixer is not None
        try:
            task.folder.mkdir(parents=True, exist_ok=True)
            status = self.fixer(task, store)
            if status not in FINAL:
                raise ValueError(f"the fixer returned {status!r}")
            message = "finished" if status != "not_fixed" else "no fix that passed every check"
            state = "succeeded" if status != "not_fixed" else "failed"
        except BaseException as exc:  # a fix may fail in any way; the backend keeps running
            status, state, message = "not_fixed", "failed", short_message(exc)
        store.update_fix_job(task.job_id, {
            "state": "succeeded" if state == "succeeded" else "failed",
            "finished_at": now_iso()})  # fmt: skip
        store.update_incident(task.incident_id, {"status": status})
        store.add_event(task.incident_id, "fix", state, message, {"job": task.job_id})
