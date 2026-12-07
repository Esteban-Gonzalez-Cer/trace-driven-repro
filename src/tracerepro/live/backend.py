"""The live demo's backend: crash reports, incidents, uptime and dashboard commands.

    make demo-backend            # writes to Supabase (SUPABASE_URL, SUPABASE_SECRET_KEY in .env)
    make demo-backend MEMORY=1   # keeps everything in memory, for a try without Supabase
    make demo-backend FIX=1      # also fixes new incidents (Docker + the Claude plan)
    make demo-backend FIX=1 PUBLISH=1   # ... and opens draft PRs on the project's repository

Crash reports reach it through Supabase: apps send them to the public receiver (the project's
DSN on the dashboard), and this backend pulls them. It accepts no connection from the internet.
With the GitHub App set up (`GITHUB_APP_ID`, `GITHUB_APP_KEY_FILE`, `GITHUB_OWNER` in `.env`;
docs/demo/PROJECTS.md) it also lists the owner's repositories on request (`sync_repos`), checks
new and edited projects, and fixes and publishes per project. Every ready project's deployed
server is health-checked, and every hour old rows are cleaned up (live/cleanup.py).
For the demo app on this Mac (`make demo-backend PROJECT=N`), `--project-id N --health-url ...`
checks its /health and runs the dashboard's traffic simulator against it (live/traffic.py);
`--local-ingest` also takes its crash reports on 127.0.0.1 (DSN
`http://<DEMO_INGEST_KEY>@127.0.0.1:8765/<N>`), for a try without the public receiver.
Without `--fix`, a new incident's fix is recorded as skipped.
"""

from __future__ import annotations

import argparse
import logging
import threading
from pathlib import Path
from typing import Any

from tracerepro.experiment import load_config
from tracerepro.live.cleanup import Cleanup
from tracerepro.live.commands import CommandPoller
from tracerepro.live.env_file import ENV_FILE, read_env_file, require
from tracerepro.live.github_app import (
    APP_ID_KEY,
    KEY_FILE_KEY,
    OWNER_KEY,
    GitHubApp,
    GitHubAppSettings,
    ProjectChecker,
    sync_repos,
)
from tracerepro.live.incidents import MAX_FIXES_PER_DAY, IncidentManager
from tracerepro.live.ingest import INGEST_KEY, MIN_KEY, create_ingest_app
from tracerepro.live.raw_events import RawEventPoller
from tracerepro.live.server import DEMO_CONFIG, HOST, PORT
from tracerepro.live.store import MemoryStore, Store, SupabaseStore
from tracerepro.live.traffic import ONLY_HERE, TrafficSimulator
from tracerepro.live.uptime import PublicUptime, UptimeMonitor

HEALTH_URL = "http://127.0.0.1:8100/health"


def load_app(path: Path = ENV_FILE) -> GitHubApp | None:
    """The GitHub App, when `.env` names one; a half-set or unsafe setup stops the backend."""
    if not read_env_file({APP_ID_KEY, KEY_FILE_KEY, OWNER_KEY}, path):
        return None
    return GitHubApp(GitHubAppSettings.from_env_file(path))


def handlers(
    manager: IncidentManager,
    store: Store,
    app: GitHubApp | None,
    traffic: TrafficSimulator | None = None,
) -> dict[str, Any]:
    def retry_fix(args: dict[str, Any], who: str | None) -> str:
        return manager.request_fix(int(args["incident_id"]), who=who or "unknown user")

    def traffic_start(args: dict[str, Any], who: str | None) -> str:
        if traffic is None:
            return ONLY_HERE
        return traffic.start(int(args["project_id"]))

    def traffic_stop(args: dict[str, Any], who: str | None) -> str:
        if traffic is None:
            return ONLY_HERE
        return traffic.stop(int(args["project_id"]))

    def sync(args: dict[str, Any], who: str | None) -> str:
        if app is None:
            return "the GitHub App is not set up on this backend (docs/demo/PROJECTS.md)"
        return sync_repos(app, store)

    return {"retry_fix": retry_fix, "traffic_start": traffic_start,
            "traffic_stop": traffic_stop, "sync_repos": sync}  # fmt: skip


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
    app = load_app()
    if args.publish and app is None:
        parser.error("--publish needs the GitHub App (docs/demo/PROJECTS.md)")
    print(f"GitHub App: {app!r}" if app else "GitHub App: not set up (sync_repos is off)")
    fixer = None
    if args.fix:
        from tracerepro.live.fix import AppSettings, LiveFixer

        def token_for(settings: AppSettings) -> str | None:
            if app is None or not settings.installation_id:
                return None
            return app.token(settings.installation_id, settings.repo_id)

        publisher_for = app.publisher if (app and args.publish) else None
        fixer = LiveFixer(load_config(DEMO_CONFIG), token_for=token_for,
                          publisher_for=publisher_for)  # fmt: skip
    manager = IncidentManager(store, fixer, max_fixes_per_day=args.max_fixes_per_day)
    if closed := manager.recover():
        print(f"closed {closed} fix job(s) left unfinished by an earlier run")
    stop = threading.Event()
    local = frozenset({args.project_id}) if args.health_url else frozenset()
    traffic = TrafficSimulator(args.health_url, args.project_id) if args.health_url else None
    workers: list[Any] = [
        RawEventPoller(store, manager),
        CommandPoller(store, handlers(manager, store, app, traffic)),
        PublicUptime(store, skip=local),
        Cleanup(store),
    ]
    if app is not None:
        workers.append(ProjectChecker(store, app))
    if args.health_url:
        workers.append(UptimeMonitor(store, args.health_url, args.project_id))
    for worker in workers:
        threading.Thread(target=worker.run, args=(stop,), daemon=True).start()
    try:
        if args.local_ingest:
            import uvicorn

            key = require(read_env_file({INGEST_KEY}), INGEST_KEY, min_length=MIN_KEY)
            project = int(args.project_id)
            ingest = create_ingest_app(lambda event: manager.receive(event, project), key,
                                    project=str(project))  # fmt: skip
            uvicorn.run(ingest, host=HOST, port=args.port, log_level="info")
        else:
            while not stop.wait(3600):
                pass
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()


if __name__ == "__main__":
    main()
