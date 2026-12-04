"""The preview and replay, against a fake Docker client: the hardening, the network, the cleanup."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tracerepro.live.preview import (
    REPLAY_SCRIPT,
    ReplayResult,
    Reply,
    _parse,
    replay_before_and_after,
    replay_once,
)
from tracerepro.live.sentry_event import Replay
from tracerepro.sandbox.runner import SANDBOX_LABEL

REQUEST = Replay("POST", "/carts/1/discount", "", {"code": "welcome10"})


class FakeContainer:
    def __init__(self, client: FakeDocker, command: list[str], kw: dict[str, Any]) -> None:
        self.client, self.command, self.kw = client, command, kw
        self.removed = False

    def wait(self, timeout: float) -> dict[str, int]:
        if self.client.hang:
            raise __import__("requests").exceptions.ReadTimeout("slow")
        return {"StatusCode": 0}

    def logs(self, stdout: bool, stderr: bool) -> bytes:
        marker = self.command[7]
        return f"noise\n{marker}{json.dumps(self.client.reply)}\n".encode()

    def remove(self, force: bool) -> None:
        self.removed = True


class FakeNetwork:
    def __init__(self, name: str, kw: dict[str, Any]) -> None:
        self.name, self.kw, self.removed = name, kw, False

    def remove(self) -> None:
        self.removed = True


class FakeDocker:
    def __init__(self, reply: dict[str, Any] | None = None, hang: bool = False) -> None:
        self.reply = reply or {"status": 200, "body": "{}"}
        self.hang = hang
        self.containers = self
        self.networks = self
        self.started: list[FakeContainer] = []
        self.nets: list[FakeNetwork] = []

    def create(self, name: str, **kw: Any) -> FakeNetwork:  # networks.create
        self.nets.append(FakeNetwork(name, kw))
        return self.nets[-1]

    def run(self, image: str, command: list[str], **kw: Any) -> FakeContainer:
        if self.reply.get("refuse_start"):
            raise RuntimeError("cannot start")
        self.started.append(FakeContainer(self, command, kw))
        return self.started[-1]


def test_both_containers_are_locked_down_on_an_internal_network(tmp_path: Path):
    client = FakeDocker()
    reply = replay_once("bug_env:live-x", tmp_path, REQUEST, app="shop.main:app",
                        client=client)  # type: ignore[arg-type]  # fmt: skip
    assert reply == Reply(200, "{}")
    [net] = client.nets
    assert net.kw == {"driver": "bridge", "internal": True, "labels": {SANDBOX_LABEL: "1"}}
    app, replayer = client.started
    assert app.command[:4] == ["python", "-m", "uvicorn", "shop.main:app"]
    assert app.kw["volumes"] == {str(tmp_path.resolve()): {"bind": "/repo", "mode": "ro"}}
    for container in (app, replayer):
        kw = container.kw
        assert kw["network"] == net.name and "ports" not in kw
        assert kw["user"] == "1000:1000" and kw["read_only"] is True
        assert kw["cap_drop"] == ["ALL"] and kw["security_opt"] == ["no-new-privileges"]
        assert kw["mem_limit"] == kw["memswap_limit"] == "512m" and kw["pids_limit"] == 128
        assert kw["labels"] == {SANDBOX_LABEL: "1"}
        assert not any("SENTRY" in k or "TOKEN" in k or "KEY" in k for k in kw["environment"])
        assert container.removed
    assert replayer.command[:3] == ["python", "-I", "-c"]
    assert replayer.command[4] == app.kw["name"]
    assert json.loads(replayer.command[6]) == REQUEST.to_dict()
    assert net.removed


def test_everything_is_removed_when_the_replay_hangs(tmp_path: Path):
    client = FakeDocker(hang=True)
    reply = replay_once("img", tmp_path, REQUEST, app="a:app", client=client)  # type: ignore[arg-type]
    assert reply == Reply(None, error="the replay timed out")
    assert all(c.removed for c in client.started) and client.nets[0].removed


def test_the_network_is_removed_when_a_container_cannot_start(tmp_path: Path):
    client = FakeDocker({"refuse_start": True})
    with pytest.raises(RuntimeError):
        replay_once("img", tmp_path, REQUEST, app="a:app", client=client)  # type: ignore[arg-type]
    assert client.nets[0].removed


def test_before_and_after_use_their_own_trees(tmp_path: Path):
    client = FakeDocker()
    before, after = tmp_path / "before", tmp_path / "after"
    replay_before_and_after("img", before, after, REQUEST, app="a:app", client=client)
    mounts = [next(iter(c.kw["volumes"])) for c in client.started if "volumes" in c.kw]
    assert mounts == [str(before.resolve()), str(after.resolve())]


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ('M {"status": 500, "body": "Internal"}', Reply(500, "Internal")),
        ('M {"status": 200, "body": "a"}\nM {"status": 201, "body": "b"}', Reply(201, "b")),
        ('M {"error": "no start"}', Reply(None, error="no start")),
        ('M {"status": 999}', Reply(None, error="no status")),
        ('M {"status": true}', Reply(None, error="no status")),
        ("M not json", Reply(None, error="the replay's result is not JSON")),
        ('{"status": 200}', Reply(None, error="the replay printed no result")),
    ],
)
def test_parse(output, expected):
    assert _parse(output, "M ") == expected


@pytest.mark.parametrize(
    ("before", "after", "verdict"),
    [
        (Reply(500), Reply(200), "fixed"),
        (Reply(500), Reply(502), "still_failing"),
        (Reply(404), Reply(404), "not_reproduced"),
        (Reply(None, error="x"), Reply(200), "preview_failed"),
        (Reply(500), Reply(None, error="x"), "preview_failed"),
    ],
)
def test_verdicts(before, after, verdict):
    result = ReplayResult(before, after)
    assert result.verdict == verdict and result.to_dict()["verdict"] == verdict
    assert result.summary()


def test_the_replay_script_is_standard_library_only():
    imported = REPLAY_SCRIPT.split("\n")[1]
    assert imported == "import json, sys, time, urllib.error, urllib.request"
    compile(REPLAY_SCRIPT, "<replay>", "exec")


# -- per project (C4) ------------------------------------------------------------------------


def test_asgi_and_wsgi_apps_start_from_an_argument_list():
    from tracerepro.live.preview import server_command

    assert server_command("asgi", "shop.main:app", 8000) == [
        "python",
        "-m",
        "uvicorn",
        "shop.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        "8000",
    ]
    assert server_command("wsgi", "shop.wsgi:application", 8000) == [
        "python", "-m", "gunicorn", "shop.wsgi:application", "--bind", "0.0.0.0:8000",
        "--workers", "1", "--worker-tmp-dir", "/tmp"]  # fmt: skip


@pytest.mark.parametrize(
    ("kind", "app"),
    [("asgi", "shop:app --reload"), ("asgi", "shop;rm -rf /:app"), ("asgi", "shop"),
     ("cgi", "shop:app"), ("wsgi", "1shop:app")],
)  # fmt: skip
def test_anything_else_is_refused(kind, app):
    from tracerepro.live.preview import server_command

    with pytest.raises(ValueError):
        server_command(kind, app, 8000)


@pytest.mark.parametrize("path", ["health", "/../x", "//x", "/a?b=1", "/a b"])
def test_the_health_path_is_checked(path):
    from tracerepro.live.preview import check_health_path

    with pytest.raises(ValueError):
        check_health_path(path)
