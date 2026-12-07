"""Every hour, ask the database to delete rows that are no longer needed.

`prune_old_rows` (migration 20261207000000_limits.sql) deletes health checks older than 7 days,
per-minute counters older than 1 day, handled commands older than 30 days and crash reports
still waiting after 2 days. Incidents, their timelines and fix jobs are kept.
"""

from __future__ import annotations

import logging
import threading

from tracerepro.live.store import Store

log = logging.getLogger(__name__)

INTERVAL = 3600.0


class Cleanup:
    def __init__(self, store: Store, interval: float = INTERVAL) -> None:
        self.store = store
        self.interval = interval

    def run_once(self) -> dict[str, int] | None:
        try:
            counts = self.store.prune_old_rows()
        except Exception as exc:  # the store being down must not stop the cleanup
            log.warning("cleanup failed: %s", exc)
            return None
        if any(counts.values()):
            log.info("cleanup deleted %s", ", ".join(f"{n} {t}" for t, n in counts.items() if n))
        return counts

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.run_once()
            if stop.wait(self.interval):
                return
