"""Dashboard buttons: rows in `commands`, polled every few seconds and run if they are known.

Only signed-in, allow-listed users can add a row (S2's row-level security), and only with the
names below; the backend checks again anyway. It also checks each command's arguments
exactly, refuses a command older than `stale_after` seconds (a button pressed while the backend
was off does not fire hours later), runs it, and writes the result and who asked to the log.
The dashboard never reaches this Mac: the backend pulls the commands.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from tracerepro.live.jobs import short_message
from tracerepro.live.store import COMMANDS, Command, Store

log = logging.getLogger(__name__)

INTERVAL = 3.0
STALE_AFTER = 300.0
ARGUMENTS = {
    "traffic_start": {"project_id"},
    "traffic_stop": {"project_id"},
    "retry_fix": {"incident_id"},
    "sync_repos": set(),
}
assert set(ARGUMENTS) == COMMANDS

# args, who asked (the user's id) -> a short result for the dashboard
Handler = Callable[[dict[str, Any], str | None], str]


def check_arguments(name: str, args: dict[str, Any]) -> str | None:
    """Why the arguments are wrong, or None."""
    if set(args) != ARGUMENTS[name]:
        return f"{name} takes {sorted(ARGUMENTS[name]) or 'no arguments'}"
    for key in ARGUMENTS[name]:
        value = args[key]
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            return f"{key} must be a positive whole number"
    return None


class CommandPoller:
    def __init__(
        self,
        store: Store,
        handlers: Mapping[str, Handler],
        *,
        interval: float = INTERVAL,
        stale_after: float = STALE_AFTER,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        unknown = set(handlers) - COMMANDS
        if unknown:
            raise ValueError(f"no such commands: {sorted(unknown)}")
        self.store = store
        self.handlers = dict(handlers)
        self.interval = interval
        self.stale_after = stale_after
        self._clock = clock

    def _age(self, command: Command) -> float | None:
        try:
            created = datetime.fromisoformat(command.created_at)
        except ValueError:
            return None
        if created.tzinfo is None:
            return None
        return (self._clock() - created).total_seconds()

    def handle(self, command: Command) -> str:
        handler = self.handlers.get(command.name)
        if command.name not in COMMANDS or handler is None:
            return "refused: not a command this backend runs"
        age = self._age(command)
        if age is None or age > self.stale_after:
            return "expired: not run"
        why = check_arguments(command.name, command.args)
        if why:
            return f"refused: {why}"
        try:
            return handler(dict(command.args), command.requested_by)[:2000]
        except Exception as exc:
            return f"failed: {short_message(exc)}"

    def poll_once(self) -> int:
        commands = self.store.pending_commands()
        for command in commands:
            result = self.handle(command)
            self.store.finish_command(command.id, result)
            log.info("command %d %s from user %s: %s", command.id, command.name,
                     command.requested_by or "?", result)  # fmt: skip
        return len(commands)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:  # the store being down must not stop the poller
                log.error("commands: %s", type(exc).__name__)
            stop.wait(self.interval)
