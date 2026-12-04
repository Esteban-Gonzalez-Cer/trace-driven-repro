"""Preview and replay (S5): run the app from a source tree and send it the request that crashed.

The app runs from the bug's image (`bug_env:live-…`, built from the release commit with the
app's locked dependencies), with the tree to try mounted read-only over `/repo`. The image's
editable install points there, so no second build is needed and no patched code runs at build
time. A second, one-shot container sends the captured request and prints the reply.

Both containers get the sandbox's hardening: a non-root user, every capability dropped,
`no-new-privileges`, a read-only root file system with a small `/tmp`, memory, CPU and process
limits, and the sandbox label (so `remove_leftover_sandboxes` clears them after a crash). They
share an **internal** Docker network: no route to the internet or to this Mac, and no published
port. The app gets no Sentry DSN and no secret of any kind. Containers and network are removed
afterwards, whatever happens.

The replay runs twice, on the release as it is and on the fixed tree, so "500 before, 200 after"
is shown rather than assumed. A request that depended on earlier ones (a cart made before, say)
does not crash a fresh app, and the result says so instead of claiming a fix.

Since C4 the app is a project's: an ASGI app (FastAPI, Starlette, Django's ASGI) starts with
`python -m uvicorn <module:attr>`, a WSGI app (Flask, Django's WSGI) with `python -m gunicorn`,
both from an argument list (never a shell), and the replay waits on the project's health path.
The module and the path are checked here as strictly as the database checks them.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docker
import docker.errors
import requests
from docker.types import LogConfig

from tracerepro.live.sentry_event import Replay
from tracerepro.sandbox.runner import FALLBACK_UID, REPO_MOUNT, SANDBOX_LABEL

PREVIEW_PORT = 8000
START_TIMEOUT_S = 30.0
RUN_TIMEOUT_S = 90.0
BODY_LIMIT = 2_000
_API_ERRORS = (docker.errors.APIError, requests.exceptions.RequestException)
_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,59}(\.[A-Za-z_][A-Za-z0-9_]{0,59}){0,5}"
                     r":[A-Za-z_][A-Za-z0-9_]{0,59}")  # fmt: skip
_HEALTH = re.compile(r"/[A-Za-z0-9._~/-]{0,199}")
SERVER_KINDS = ("asgi", "wsgi")


def server_command(kind: str, app: str, port: int) -> list[str]:
    """How the preview starts the app: an argument list, checked, never a shell line."""
    if not _MODULE.fullmatch(app):
        raise ValueError("the app must be module:attribute")
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ValueError("bad port")
    if kind == "asgi":
        return ["python", "-m", "uvicorn", app, "--host", "0.0.0.0", "--port", str(port)]
    if kind == "wsgi":
        return ["python", "-m", "gunicorn", app, "--bind", f"0.0.0.0:{port}", "--workers", "1",
                "--worker-tmp-dir", "/tmp"]  # fmt: skip
    raise ValueError("the server kind must be asgi or wsgi")


def check_health_path(path: str) -> str:
    if not _HEALTH.fullmatch(path) or ".." in path or "//" in path:
        raise ValueError("the health path must be a plain absolute path")
    return path


# Runs in the one-shot container (`python -I -c`), with argv: host, port, request JSON, marker,
# start timeout, health path. Only the standard library; prints one marked JSON line.
REPLAY_SCRIPT = r"""
import json, sys, time, urllib.error, urllib.request
host, port, raw, marker = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
wait, health = float(sys.argv[5]), sys.argv[6]
def say(**data):
    print(marker + json.dumps(data), flush=True)
    sys.exit(0)
req = json.loads(raw)
base = "http://%s:%d" % (host, port)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.monotonic() + wait
while True:
    try:
        opener.open(base + health, timeout=2).read()
        break
    except Exception:
        if time.monotonic() > deadline:
            say(error="the preview did not start")
        time.sleep(0.5)
url = base + req["path"] + ("?" + req["query"] if req["query"] else "")
data = None if req["body"] is None else json.dumps(req["body"]).encode()
headers = {"Content-Type": "application/json"} if data is not None else {}
request = urllib.request.Request(url, data=data, method=req["method"], headers=headers)
try:
    with opener.open(request, timeout=15) as reply:
        status, body = reply.status, reply.read(%(limit)d)
except urllib.error.HTTPError as exc:
    status, body = exc.code, exc.read(%(limit)d)
except Exception as exc:
    say(error=type(exc).__name__)
say(status=status, body=body.decode("utf-8", "replace"))
""".replace("%(limit)d", str(BODY_LIMIT))


@dataclass(frozen=True)
class PreviewLimits:
    memory: str = "512m"
    cpus: float = 1.0
    pids: int = 128
    tmpfs_size: str = "64m"


@dataclass(frozen=True)
class Reply:
    """What one replay got: an HTTP status and the start of the body, or why there was none."""

    status: int | None
    body: str = ""
    error: str | None = None

    @property
    def crashed(self) -> bool:
        return self.status is not None and self.status >= 500

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "body": self.body[:500], "error": self.error}


@dataclass(frozen=True)
class ReplayResult:
    before: Reply
    after: Reply

    @property
    def verdict(self) -> str:
        """fixed, still_failing, not_reproduced or preview_failed."""
        if self.after.status is None or self.before.status is None:
            return "preview_failed"
        if self.after.crashed:
            return "still_failing"
        return "fixed" if self.before.crashed else "not_reproduced"

    def summary(self) -> str:
        before, after = (r.status or r.error for r in (self.before, self.after))
        return {
            "fixed": f"fixed: {before} before the fix, {after} after",
            "still_failing": f"still failing: {after} after the fix",
            "not_reproduced": f"the request alone did not crash the app ({before}); "
            "it may depend on earlier requests",
            "preview_failed": f"the preview could not be checked ({before} / {after})",
        }[self.verdict]

    def to_dict(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "summary": self.summary(),
                "before": self.before.to_dict(), "after": self.after.to_dict()}  # fmt: skip


PREVIEW_LIMITS = PreviewLimits()


def _hardened(limits: PreviewLimits) -> dict[str, Any]:
    return {
        "user": f"{FALLBACK_UID}:{FALLBACK_UID}",
        "read_only": True,
        "tmpfs": {"/tmp": f"rw,nosuid,nodev,noexec,size={limits.tmpfs_size}"},
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges"],
        "pids_limit": limits.pids,
        "nano_cpus": int(limits.cpus * 1e9),
        "mem_limit": limits.memory,
        "memswap_limit": limits.memory,
        "environment": {"PYTHONDONTWRITEBYTECODE": "1", "HOME": "/tmp"},
        "labels": {SANDBOX_LABEL: "1"},
        "log_config": LogConfig(type=LogConfig.types.JSON, config={"max-size": "10m"}),
    }


def _parse(output: str, marker: str) -> Reply:
    lines = [line for line in output.splitlines() if line.startswith(marker)]
    if not lines:
        return Reply(None, error="the replay printed no result")
    try:
        data = json.loads(lines[-1][len(marker) :])
    except json.JSONDecodeError:
        return Reply(None, error="the replay's result is not JSON")
    status = data.get("status")
    if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
        return Reply(status, str(data.get("body", ""))[:BODY_LIMIT])
    return Reply(None, error=str(data.get("error") or "no status")[:200])


def replay_once(
    image: str,
    tree: Path,
    request: Replay,
    *,
    app: str,
    port: int = PREVIEW_PORT,
    server_kind: str = "asgi",
    health_path: str = "/health",
    client: docker.DockerClient | None = None,
    limits: PreviewLimits = PREVIEW_LIMITS,
    timeout_s: float = RUN_TIMEOUT_S,
) -> Reply:
    """Start the app from `tree` on an internal network, send `request` once, tear it all down."""
    command = server_command(server_kind, app, port)
    health = check_health_path(health_path)
    client = client or docker.from_env()
    tag = secrets.token_hex(6)
    net_name, app_name = f"tracerepro-preview-{tag}", f"tracerepro-app-{tag}"
    marker = f"TRACEREPRO-REPLAY-{secrets.token_hex(8)} "
    network = client.networks.create(net_name, driver="bridge", internal=True,
                                     labels={SANDBOX_LABEL: "1"})  # fmt: skip
    started: list[Any] = []
    try:
        started.append(client.containers.run(
            image, command, name=app_name, network=net_name, working_dir=REPO_MOUNT, detach=True,
            volumes={str(tree.resolve()): {"bind": REPO_MOUNT, "mode": "ro"}},
            **_hardened(limits),
        ))  # fmt: skip
        replayer = client.containers.run(
            image, ["python", "-I", "-c", REPLAY_SCRIPT, app_name, str(port),
                    json.dumps(request.to_dict()), marker, str(START_TIMEOUT_S), health],
            network=net_name, detach=True, **_hardened(limits),
        )  # fmt: skip
        started.append(replayer)
        try:
            replayer.wait(timeout=timeout_s)
        except _API_ERRORS:
            return Reply(None, error="the replay timed out")
        output = replayer.logs(stdout=True, stderr=False).decode("utf-8", "replace")
        return _parse(output, marker)
    finally:
        for container in started:
            with contextlib.suppress(*_API_ERRORS):
                container.remove(force=True)
        with contextlib.suppress(*_API_ERRORS):
            network.remove()


def replay_before_and_after(
    image: str, before: Path, after: Path, request: Replay, **kw: Any
) -> ReplayResult:
    """The same request, on the release as it is and on the fixed tree."""
    return ReplayResult(replay_once(image, before, request, **kw),
                        replay_once(image, after, request, **kw))  # fmt: skip
