"""Incidents: grouping, the fix queue, the daily cap, retries, and the commands that reach them."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tracerepro.live import backend, incidents
from tracerepro.live.commands import CommandPoller
from tracerepro.live.incidents import FixTask, IncidentManager
from tracerepro.live.store import MemoryStore, Repo, Store

from .test_sentry_event import SHA, app_frame, event


def crash_event(function: str = "discount_for", **over: Any) -> dict[str, Any]:
    return event(app_frame(function=function), **over)


def steps(store: MemoryStore, incident_id: int = 1) -> list[tuple[str, str]]:
    return [(e["step"], e["state"]) for e in store.events if e["incident_id"] == incident_id]


def demo_store() -> MemoryStore:
    """A store with one checked project (id 1), as after linking a repository on the dashboard."""
    store = MemoryStore()
    store.add_project(Repo(77, "owner/shop", "owner", False, "main", 5))
    store.set_project_status(1, "ready", "checked")
    return store


def manager(tmp_path: Path, fixer: Any = None, **kw: Any) -> tuple[IncidentManager, MemoryStore]:
    store = kw.pop("store", None) or demo_store()
    return IncidentManager(store, fixer, root=tmp_path, background=False, **kw), store


def fixed(task: FixTask, store: Store) -> str:
    store.add_event(task.incident_id, "sandbox_tests", "succeeded", "the app's tests pass")
    return "pr_opened"


def test_a_new_crash_opens_an_incident_and_runs_a_fix(tmp_path):
    seen: list[FixTask] = []

    def fixer(task: FixTask, store: Store) -> str:
        seen.append(task)
        return fixed(task, store)

    m, store = manager(tmp_path, fixer)
    assert m.receive(crash_event(), 1) == "incident 1: new"
    assert steps(store) == [("detected", "info"), ("fix", "info"), ("fix", "started"),
                            ("sandbox_tests", "succeeded"), ("fix", "succeeded")]  # fmt: skip
    assert store.incidents[1]["status"] == "pr_opened"
    [job] = store.jobs.values()
    assert job["state"] == "succeeded" and job["started_at"] <= job["finished_at"]
    assert seen[0].crash.release_sha == SHA and seen[0].folder == tmp_path / "1" / str(job["id"])
    assert seen[0].folder.is_dir()


def test_a_known_crash_only_counts(tmp_path):
    m, store = manager(tmp_path, fixed)
    m.receive(crash_event(), 1)
    assert m.receive(crash_event(), 1) == "incident 1: seen again"
    assert store.incidents[1]["event_count"] == 2 and len(store.jobs) == 1


def test_a_failing_fix_is_not_fixed_and_not_retried(tmp_path):
    def broken(task: FixTask, store: Store) -> str:
        raise RuntimeError("the sandbox broke\nbadly")

    m, store = manager(tmp_path, broken)
    m.receive(crash_event(), 1)
    m.receive(crash_event(), 1)
    assert store.incidents[1]["status"] == "not_fixed" and len(store.jobs) == 1
    assert store.events[-1]["message"] == "RuntimeError: the sandbox broke badly"
    assert [j["state"] for j in store.jobs.values()] == ["failed"]


def test_a_fixer_must_say_how_it_ended(tmp_path):
    m, store = manager(tmp_path, lambda task, store: "done!")
    m.receive(crash_event(), 1)
    assert store.incidents[1]["status"] == "not_fixed"


def test_the_daily_cap_holds_across_restarts(tmp_path):
    m, store = manager(tmp_path, fixed, max_fixes_per_day=2)
    for name in ("a", "b", "c"):
        m.receive(crash_event(name), 1)
    assert [r["status"] for r in store.incidents.values()] == ["pr_opened", "pr_opened", "new"]
    assert store.events[-1]["message"] == "the daily cap of 2 fixes is reached"
    again, _ = manager(tmp_path, fixed, max_fixes_per_day=2, store=store)
    again.receive(crash_event("d"), 1)
    assert store.incidents[4]["status"] == "new" and len(store.jobs) == 2


def test_new_incidents_per_project_and_day_are_capped(tmp_path, monkeypatch):
    # Made-up crashes with ever new function names must not open incidents without end.
    monkeypatch.setattr(incidents, "MAX_NEW_INCIDENTS_PER_DAY", 3)
    m, store = manager(tmp_path)
    for name in ("a", "b", "c"):
        assert m.receive(crash_event(name), 1).endswith(": new")
    assert m.receive(crash_event("d"), 1) == "dropped: too many new incidents today"
    assert len(store.incidents) == 3 and m.dropped == 1
    assert m.receive(crash_event("a"), 1) == "incident 1: seen again"  # known ones still count


def test_only_recent_crashes_stay_in_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(incidents, "MAX_CRASHES_IN_MEMORY", 2)
    m, _ = manager(tmp_path)
    for name in ("a", "b", "c"):
        m.receive(crash_event(name), 1)
    assert list(m._crashes) == [2, 3]
    assert m.crash_of(1) is not None  # read back from disk


@pytest.mark.parametrize("status", ["checking", "error"])
def test_a_project_that_is_not_ready_uses_no_fix(tmp_path, status):
    m, store = manager(tmp_path, fixed)
    store.set_project_status(1, status, "")
    m.receive(crash_event(), 1)
    assert not store.jobs and store.incidents[1]["status"] == "new"
    assert f"the project is {status}, not ready" in store.events[-1]["message"]


class FlakyStore(MemoryStore):
    """A store whose writes fail while `down` is set, as during a Supabase outage."""

    down = False

    def update_fix_job(self, job_id: int, fields: dict[str, Any]) -> None:
        if self.down:
            raise RuntimeError("Supabase is unreachable")
        super().update_fix_job(job_id, fields)


def flaky_store() -> FlakyStore:
    store = FlakyStore()
    store.add_project(Repo(77, "owner/shop", "owner", False, "main", 5))
    store.set_project_status(1, "ready", "checked")
    return store


def test_a_store_outage_during_a_fix_does_not_stop_the_worker(tmp_path):
    ran: list[int] = []

    def fixer(task: FixTask, store: Store) -> str:
        ran.append(task.incident_id)
        return "pr_opened"

    store = flaky_store()
    m, _ = manager(tmp_path, fixer, store=store)
    store.down = True
    m.receive(crash_event("a"), 1)  # cannot even start: no fix runs, nothing is raised
    store.down = False
    m.receive(crash_event("b"), 1)  # the next one still runs
    assert ran == [2] and store.incidents[2]["status"] == "pr_opened"


def test_a_fix_left_unfinished_is_closed_at_start_and_can_be_retried(tmp_path):
    m, store = manager(tmp_path)  # no fixer: incidents stay new
    m.receive(crash_event(), 1)
    job = store.create_fix_job(1)  # as left by a backend stopped mid-fix
    store.update_incident(1, {"status": "fixing"})
    again, _ = manager(tmp_path, fixed, store=store)
    assert again.recover() == 1
    assert store.jobs[job]["state"] == "failed" and store.incidents[1]["status"] == "not_fixed"
    assert "restarted" in store.events[-1]["message"]
    assert again.recover() == 0


def test_a_stale_fixing_incident_can_be_retried(tmp_path):
    m, store = manager(tmp_path, fixed)
    m.receive(crash_event(), 1)
    store.update_incident(1, {"status": "fixing"})  # nothing runs here any more
    assert m.request_fix(1, who="user-1").startswith("queued")


def test_no_fixer_or_no_release_means_skipped(tmp_path):
    m, store = manager(tmp_path)
    m.receive(crash_event(), 1)
    assert store.events[-1]["message"] == "fixing is not set up on this backend"
    m, store = manager(tmp_path / "b", fixed)
    m.receive(crash_event(release="v1"), 1)
    assert "no release commit" in store.events[-1]["message"] and not store.jobs


def test_a_person_can_retry_a_failed_fix(tmp_path):
    outcomes = iter(["not_fixed", "pr_opened"])
    m, store = manager(tmp_path, lambda task, store: next(outcomes))
    m.receive(crash_event(), 1)
    assert store.incidents[1]["status"] == "not_fixed"
    assert m.request_fix(1, who="user-1").startswith("queued as job")
    assert store.incidents[1]["status"] == "pr_opened"
    assert {"job": 2, "requested_by": "user-1"} in [e["details"] for e in store.events]
    assert m.request_fix(1, who="user-1") == "the incident is pr_opened: nothing to fix"
    assert m.request_fix(99, who="user-1") == "no such incident"


def test_a_retry_after_a_restart_reads_the_crash_from_disk(tmp_path):
    outcomes = iter(["not_fixed", "pr_opened"])
    seen: list[FixTask] = []

    def fixer(task: FixTask, store: Store) -> str:
        seen.append(task)
        return next(outcomes)

    m, store = manager(tmp_path, fixer)
    m.receive(crash_event(), 1)
    restarted, _ = manager(tmp_path, fixer, store=store)
    assert restarted.request_fix(1, who="u").startswith("queued")
    assert seen[1].crash.payload == seen[0].crash.payload
    assert seen[1].crash.replay == seen[0].crash.replay


def test_fixes_run_one_at_a_time_in_order(tmp_path):
    gate = threading.Event()
    running: list[int] = []
    order: list[int] = []
    overlap: list[bool] = []

    def slow(task: FixTask, store: Store) -> str:
        overlap.append(bool(running))
        running.append(task.incident_id)
        gate.wait(5)
        order.append(task.incident_id)
        running.remove(task.incident_id)
        return "pr_opened"

    store = demo_store()
    m = IncidentManager(store, slow, root=tmp_path)
    for name in ("a", "b", "c"):
        m.receive(crash_event(name), 1)
    assert m.request_fix(2, who="u") == "a fix for this incident is already queued or running"
    gate.set()
    for _ in range(100):
        if len(order) == 3:
            break
        threading.Event().wait(0.05)
    assert order == [1, 2, 3] and overlap == [False, False, False]


def test_rejected_events_are_counted(tmp_path):
    m, store = manager(tmp_path)
    assert m.receive({"exception": {"values": []}}, 1) == "rejected"
    assert m.rejected == 1 and not store.incidents


def test_the_retry_button_reaches_the_manager(tmp_path):
    m, store = manager(tmp_path, lambda task, store: "not_fixed")
    m.receive(crash_event(), 1)
    poller = CommandPoller(store, backend.handlers(m, store, None))
    store.add_command("retry_fix", {"incident_id": 1}, who="user-1")
    store.add_command("traffic_start", {"project_id": 1}, who="user-1")
    store.add_command("sync_repos", {}, who="user-1")
    assert poller.poll_once() == 3
    results = [c["result"] for c in store.commands.values()]
    assert results[0].startswith("queued as job")
    assert results[1] == "the traffic simulator runs only for the demo app on this Mac"
    assert results[2].startswith("the GitHub App is not set up on this backend")
    assert len(store.jobs) == 2


@pytest.mark.parametrize(
    ("name", "args", "age", "result"),
    [
        ("retry_fix", {"incident_id": 1, "x": 1}, 0, "refused: retry_fix takes ['incident_id']"),
        ("retry_fix", {"incident_id": True}, 0, "refused: incident_id must be a positive whole"),
        ("retry_fix", {"incident_id": "1"}, 0, "refused: incident_id must be a positive whole"),
        ("traffic_stop", {"speed": 9}, 0, "refused: traffic_stop takes ['project_id']"),
        ("traffic_stop", {"project_id": 0}, 0, "refused: project_id must be a positive whole"),
        ("drop_tables", {}, 0, "refused: not a command this backend runs"),
        ("traffic_stop", {"project_id": 1}, 600, "expired: not run"),
        ("traffic_stop", {"project_id": 1}, 0, "failed: RuntimeError: boom"),
    ],
)
def test_commands_are_checked_before_they_run(name, args, age, result):
    store = MemoryStore()

    def boom(args: dict[str, Any], who: str | None) -> str:
        raise RuntimeError("boom")

    when = (datetime.now(UTC) - timedelta(seconds=age)).isoformat()
    store.add_command(name, args, who="u", created_at=when)
    poller = CommandPoller(store, {"retry_fix": lambda a, w: "ran", "traffic_stop": boom})
    poller.poll_once()
    [row] = store.commands.values()
    assert row["result"].startswith(result) and row["handled_at"] is not None


def test_a_poller_only_takes_known_commands():
    with pytest.raises(ValueError, match="no such commands"):
        CommandPoller(MemoryStore(), {"shell": lambda a, w: ""})
