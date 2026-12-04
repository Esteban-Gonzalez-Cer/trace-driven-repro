"""Crash reports waiting in Supabase (`raw_events`), turned into incidents on this Mac.

The public receiver (supabase/functions/ingest) only checks a report's key, size and rate and
stores it as the app's Sentry SDK sent it. Everything else happens here, with the same code the
local endpoint uses: `sentry_event.convert` rebuilds the payload (variables only from the app's
own frames) and `IncidentManager.receive` groups it. Each report is deleted once handled, also
when it is rejected, so the app's request data does not stay in the database.
"""

from __future__ import annotations

import logging
import threading

from tracerepro.live.incidents import IncidentManager
from tracerepro.live.store import Store

log = logging.getLogger(__name__)

INTERVAL = 2.0
BATCH = 20


class RawEventPoller:
    def __init__(
        self, store: Store, manager: IncidentManager, *, interval: float = INTERVAL
    ) -> None:
        self.store = store
        self.manager = manager
        self.interval = interval

    def poll_once(self) -> int:
        events = self.store.pending_raw_events(BATCH)
        for raw in events:
            try:
                outcome = self.manager.receive(raw.event, raw.project_id)
            except Exception as exc:  # one bad report must not block the others
                outcome = f"failed: {type(exc).__name__}"
            self.store.delete_raw_event(raw.id)
            log.info("crash report %d for project %d: %s", raw.id, raw.project_id, outcome)
        return len(events)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                busy = self.poll_once() == BATCH
            except Exception as exc:  # the store being down must not stop the poller
                log.error("crash reports: %s", type(exc).__name__)
                busy = False
            if not busy:
                stop.wait(self.interval)
