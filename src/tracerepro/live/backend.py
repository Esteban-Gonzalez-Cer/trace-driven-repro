"""The live demo's backend: crash intake, incidents, uptime and dashboard commands.

    make demo-backend            # writes to Supabase (SUPABASE_URL, SUPABASE_SECRET_KEY in .env)
    make demo-backend MEMORY=1   # keeps everything in memory, for a try without Supabase

It listens on 127.0.0.1 only, for the app's Sentry SDK (DSN `http://<DEMO_INGEST_KEY>@
127.0.0.1:8765/1`), and otherwise only makes outgoing calls: the app's /health, and Supabase.
AI fixes (S4) and the traffic simulator (S8) plug in here later; until then, a new incident's
fix is recorded as skipped and the traffic buttons answer that they are not set up.
"""

from __future__ import annotations

import argparse
import logging
import threading
from typing import Any

from tracerepro.live.commands import CommandPoller
from tracerepro.live.env_file import read_env_file, require
from tracerepro.live.incidents import MAX_FIXES_PER_DAY, IncidentManager
from tracerepro.live.ingest import INGEST_KEY, MIN_KEY, create_ingest_app
from tracerepro.live.server import HOST, PORT
from tracerepro.live.store import MemoryStore, Store, SupabaseStore
from tracerepro.live.uptime import UptimeMonitor

HEALTH_URL = "http://127.0.0.1:8100/health"


def handlers(manager: IncidentManager) -> dict[str, Any]:
    def retry_fix(args: dict[str, Any], who: str | None) -> str:
        return manager.request_fix(int(args["incident_id"]), who=who or "unknown user")

    def not_yet(args: dict[str, Any], who: str | None) -> str:
        return "the traffic simulator is not set up on this backend yet"

    return {"retry_fix": retry_fix, "traffic_start": not_yet, "traffic_stop": not_yet}


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--health-url", default=HEALTH_URL)
    parser.add_argument("--max-fixes-per-day", type=int, default=MAX_FIXES_PER_DAY)
    parser.add_argument("--memory", action="store_true", help="keep the rows in memory")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    key = require(read_env_file({INGEST_KEY}), INGEST_KEY, min_length=MIN_KEY)
    store: Store = MemoryStore() if args.memory else SupabaseStore.from_env_file()
    manager = IncidentManager(store, max_fixes_per_day=args.max_fixes_per_day)
    stop = threading.Event()
    for worker in (UptimeMonitor(store, args.health_url), CommandPoller(store, handlers(manager))):
        threading.Thread(target=worker.run, args=(stop,), daemon=True).start()
    try:
        uvicorn.run(create_ingest_app(manager.receive, key), host=HOST, port=args.port,
                    log_level="info")  # fmt: skip
    finally:
        stop.set()


if __name__ == "__main__":
    main()
