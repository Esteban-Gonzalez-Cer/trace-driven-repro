"""Crash reports waiting in Supabase become incidents, and are deleted either way."""

from __future__ import annotations

import threading
from typing import Any

from tracerepro.live.incidents import IncidentManager
from tracerepro.live.raw_events import RawEventPoller
from tracerepro.live.store import Repo

from .test_incidents import demo_store
from .test_sentry_event import app_frame, event


def poller(tmp_path: Any) -> tuple[RawEventPoller, Any]:
    store = demo_store()
    store.add_project(Repo(78, "owner/blog", "owner", False, "main", 5))
    manager = IncidentManager(store, root=tmp_path, background=False)
    return RawEventPoller(store, manager), store


def test_reports_become_incidents_of_their_own_project(tmp_path):
    p, store = poller(tmp_path)
    store.add_raw_event(1, event(app_frame()))
    store.add_raw_event(2, event(app_frame()))
    store.add_raw_event(1, event(app_frame()))
    assert p.poll_once() == 3
    counts = sorted((r["project_id"], r["event_count"]) for r in store.incidents.values())
    assert counts == [(1, 2), (2, 1)]
    assert not store.raw_events


def test_a_rejected_or_failing_report_is_still_deleted(tmp_path):
    p, store = poller(tmp_path)
    store.add_raw_event(1, {"exception": "nonsense"})
    store.add_raw_event(99, event(app_frame()))  # a project that no longer exists
    assert p.poll_once() == 2
    assert not store.raw_events and not store.incidents
    assert p.manager.rejected == 1


def test_the_poller_survives_a_store_outage(tmp_path):
    p, store = poller(tmp_path)

    def down(limit: int = 20) -> list[Any]:
        raise ConnectionError("supabase is down")

    store.pending_raw_events = down  # type: ignore[method-assign]
    stop = threading.Event()
    stop.set()
    p.run(stop)  # returns without raising
