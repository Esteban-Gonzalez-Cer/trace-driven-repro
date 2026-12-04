"""The live demo's backend: crash reports, incidents, uptime and dashboard commands.

    make demo-backend            # writes to Supabase (SUPABASE_URL, SUPABASE_SECRET_KEY in .env)
    make demo-backend MEMORY=1   # keeps everything in memory, for a try without Supabase
    make demo-backend FIX=1      # also fixes new incidents (Docker + the Claude plan)
    make demo-backend FIX=1 PUBLISH=1   # ... and opens draft PRs on DEMO_REPO

Crash reports reach it through Supabase: apps send them to the public receiver (the project's
DSN on the dashboard), and this backend pulls them. It accepts no connection from the internet.
For an app on this Mac, `--local-ingest --project-id N` also listens on 127.0.0.1 (DSN
`http://<DEMO_INGEST_KEY>@127.0.0.1:8765/<N>`) and `--health-url` checks its /health.
Without `--fix`, a new incident's fix is recorded as skipped.
"""

from __future__ import annotations

import argparse
import logging
import threading
from typing import Any

from tracerepro.experiment import load_config
from tracerepro.live.commands import CommandPoller
from tracerepro.live.env_file import read_env_file, require
from tracerepro.live.incidents import MAX_FIXES_PER_DAY, IncidentManager
from tracerepro.live.ingest import INGEST_KEY, MIN_KEY, create_ingest_app
from tracerepro.live.publisher import Publisher, PublishSettings
from tracerepro.live.raw_events import RawEventPoller
from tracerepro.live.server import DEMO_CONFIG, HOST, PORT
from tracerepro.live.store import MemoryStore, Store, SupabaseStore
from tracerepro.live.uptime import UptimeMonitor

HEALTH_URL = "http://127.0.0.1:8100/health"


def handlers(manager: IncidentManager) -> dict[str, Any]:
    def retry_fix(args: dict[str, Any], who: str | None) -> str:
        return manager.request_fix(int(args["incident_id"]), who=who or "unknown user")

    def not_yet(args: dict[str, Any], who: str | None) -> str:
        return "the traffic simulator is not set up on this backend yet"

    def no_app(args: dict[str, Any], who: str | None) -> str:
        return "the GitHub App is not set up on this backend yet"

    return {"retry_fix": retry_fix, "traffic_start": not_yet, "traffic_stop": not_yet,
            "sync_repos": no_app}  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument(
        "--local-ingest",
        action="store_true",
        help="also take crash reports on 127.0.0.1 (needs --project-id)",
    )
    parser.add_argument("--project-id", type=int, help="the project of the app on this Mac")
    parser.add_argument("--health-url", help="the local app's /health (needs --project-id)")
    parser.add_argument("--max-fixes-per-day", type=int, default=MAX_FIXES_PER_DAY)
    parser.add_argument("--memory", action="store_true", help="keep the rows in memory")
    parser.add_argument("--fix", action="store_true", help="fix new incidents with Pipeline B2")
    parser.add_argument("--publish", action="store_true", help="open draft PRs (needs --fix)")
    args = parser.parse_args(argv)
    if args.publish and not args.fix:
        parser.error("--publish needs --fix")
    if (args.local_ingest or args.health_url) and not args.project_id:
        parser.error("--local-ingest and --health-url need --project-id")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    store: Store = MemoryStore() if args.memory else SupabaseStore.from_env_file()
    fixer = None
    if args.fix:
        from tracerepro.live.fix import LiveFixer

        publisher = None
        if args.publish:
            publisher = Publisher(PublishSettings.from_env_file())
            target = publisher.check_target()  # refuse to start rather than fail per job
            print(f"draft PRs go to {target.repo}, base {target.base}")
        fixer = LiveFixer(load_config(DEMO_CONFIG), publisher=publisher)
    manager = IncidentManager(store, fixer, max_fixes_per_day=args.max_fixes_per_day)
    stop = threading.Event()
    workers: list[Any] = [RawEventPoller(store, manager), CommandPoller(store, handlers(manager))]
    if args.health_url:
        workers.append(UptimeMonitor(store, args.health_url, args.project_id))
    for worker in workers:
        threading.Thread(target=worker.run, args=(stop,), daemon=True).start()
    try:
        if args.local_ingest:
            import uvicorn

            key = require(read_env_file({INGEST_KEY}), INGEST_KEY, min_length=MIN_KEY)
            project = int(args.project_id)
            app = create_ingest_app(lambda event: manager.receive(event, project), key,
                                    project=str(project))  # fmt: skip
            uvicorn.run(app, host=HOST, port=args.port, log_level="info")
        else:
            while not stop.wait(3600):
                pass
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()


if __name__ == "__main__":
    main()
