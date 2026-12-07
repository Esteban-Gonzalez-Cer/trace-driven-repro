"""A Sentry SDK event, turned into the benchmark's crash payload (schema 2) and a replay request.

The live demo's app reports crashes with the official Sentry SDK. The pipeline was measured on
payloads that `payload/builder.py` writes, so an event is rebuilt into that exact shape:

- frames from the first in-app frame to the innermost one, as the builder keeps them;
- an in-app frame keeps its file (repo-relative), function, line, five lines of source on each
  side and its local variables; every other frame keeps only its file, function and line;
- Sentry-only keys (`abs_path`, `module`, `colno`, `data`, tags, breadcrumbs, the request, the
  SDK's details) are dropped; memory addresses are masked as the builder masks them;
- every text is cut to the limits `payload_check.py` enforces, and the result must pass it.

The request (method, path, query, JSON body) is kept apart, for replaying it against a preview
of the fixed app. It never reaches the model: the benchmark's payloads had no request either.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from tracerepro.context.assembler import _safe_source
from tracerepro.live.payload_check import (
    LINE,
    MAX_CONTEXT_LINES,
    MAX_FRAMES,
    MAX_VALUES,
    MAX_VARS,
    PATH,
    SHORT,
    TEXT,
    VALUE,
    check_payload,
)
from tracerepro.payload.builder import CONTEXT_LINES, SCHEMA_VERSION, _mask

LEVELS = {"fatal", "error", "warning", "info", "debug"}
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
MAX_BODY = 16 * 1024  # a replayed JSON body
MAX_QUERY = 2_000
SUMMARY_VALUE = 300  # a variable as the dashboard shows it
_EVENT_ID = re.compile(r"[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{7,40}")
_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
# A Python function as Sentry names it: `name`, `Class.method`, `<module>`, `<lambda>`...
# Anything else (it is sender-controlled, and it reaches the PR text and the incident key)
# becomes "?".
_NAME = r"(?:[A-Za-z_][A-Za-z0-9_]*|<[a-z]+>)"
_FUNCTION = re.compile(rf"{_NAME}(?:\.{_NAME})*")
_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

# The event_id shape check is done by payload_check; context lines are at most what it allows.
assert CONTEXT_LINES <= MAX_CONTEXT_LINES


class EventRejected(ValueError):
    """An event that cannot become a crash payload (no in-app frame, wrong shape)."""


@dataclass(frozen=True)
class Replay:
    """The request that crashed, as the replay will send it again."""

    method: str
    path: str
    query: str
    body: dict[str, Any] | list[Any] | None

    def to_dict(self) -> dict[str, Any]:
        return {"method": self.method, "path": self.path, "query": self.query, "body": self.body}


@dataclass(frozen=True)
class Crash:
    """One received crash: the model's payload, the replay, and what groups it."""

    payload: dict[str, Any]
    replay: Replay | None
    fingerprint: str
    exception_type: str
    message: str
    file: str
    function: str
    lineno: int
    release_sha: str | None

    def summary(self) -> dict[str, Any]:
        """What the dashboard shows of the crash: the innermost in-app frame, cut short."""
        frame = innermost_app_frame(self.payload) or {}
        return {
            "exception": self.exception_type,
            "message": self.message[:500],
            "frame": {
                "file": self.file,
                "function": self.function,
                "lineno": self.lineno,
                "context_line": str(frame.get("context_line", ""))[:LINE],
                "vars": {k: v[:SUMMARY_VALUE] for k, v in (frame.get("vars") or {}).items()},
            },
            "request": (
                {"method": self.replay.method, "path": self.replay.path} if self.replay else None
            ),
            "release": self.release_sha,
        }


def _function(value: Any) -> str:
    return value if isinstance(value, str) and len(value) <= SHORT and _FUNCTION.fullmatch(
        value) else "?"  # fmt: skip


def _text(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else "" if value is None else str(value)
    return _CONTROL.sub("?", _mask(text))[:limit]


def _render(value: Any) -> str:
    """A variable as text. The SDK sends reprs for most values, JSON shapes for containers."""
    if isinstance(value, str):
        return value
    if value is None:
        return "None"
    if isinstance(value, list):
        return "[" + ", ".join(_render(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k!r}: {_render(v)}" for k, v in value.items()) + "}"
    return repr(value)


def _app_path(frame: dict[str, Any]) -> str | None:
    """The frame's repo-relative path if it is a library source file, else None."""
    name = frame.get("filename")
    if isinstance(name, str) and _safe_source(name):
        return name
    module = frame.get("module")  # an absolute filename: rebuild the path from the module
    if isinstance(module, str) and _MODULE.fullmatch(module):
        abs_path = str(frame.get("abs_path") or "")
        tail = "/__init__.py" if abs_path.endswith("/__init__.py") else ".py"
        path = module.replace(".", "/") + tail
        if _safe_source(path):
            return path
    return None


def _lines(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_text(line, LINE) for line in value[-CONTEXT_LINES:]]


def _frame(raw: dict[str, Any]) -> dict[str, Any] | None:
    line = raw.get("lineno")
    if not isinstance(line, int) or isinstance(line, bool) or not 1 <= line <= 1_000_000:
        return None
    path = _app_path(raw) if raw.get("in_app") is True else None
    frame: dict[str, Any] = {
        "filename": path or _text(raw.get("filename") or raw.get("module") or "?", PATH),
        "function": _function(raw.get("function")),
        "lineno": line,
        "in_app": path is not None,
    }
    if path is None:
        return frame
    frame["pre_context"] = _lines(raw.get("pre_context"))
    if isinstance(raw.get("context_line"), str):
        frame["context_line"] = _text(raw["context_line"], LINE)
    frame["post_context"] = [_text(x, LINE) for x in (raw.get("post_context") or [])][
        :CONTEXT_LINES
    ]
    variables = raw.get("vars")
    if isinstance(variables, dict) and variables:
        names = sorted(k for k in variables if isinstance(k, str) and 0 < len(k) <= SHORT)
        frame["vars"] = {k: _text(_render(variables[k]), VALUE) for k in names[:MAX_VARS]}
    return frame


def _value(raw: dict[str, Any]) -> dict[str, Any] | None:
    kind = raw.get("type")
    trace = raw.get("stacktrace")
    if not isinstance(kind, str) or not _TYPE.fullmatch(kind) or len(kind) > SHORT:
        return None
    if not isinstance(trace, dict) or not isinstance(trace.get("frames"), list):
        return None
    frames = [f for f in map(_frame, filter(lambda f: isinstance(f, dict), trace["frames"])) if f]
    first = next((i for i, f in enumerate(frames) if f["in_app"]), None)
    if first is None:
        return None
    frames = frames[first:][-MAX_FRAMES:]
    if not any(f["in_app"] for f in frames):
        return None
    module = raw.get("module")
    raw_mechanism = raw.get("mechanism")
    mechanism: dict[str, Any] = raw_mechanism if isinstance(raw_mechanism, dict) else {}
    return {
        "type": kind,
        "module": module if isinstance(module, str) and _MODULE.fullmatch(module) else "builtins",
        "value": _text(raw.get("value"), TEXT),
        "mechanism": {
            "type": _text(mechanism.get("type") or "generic", SHORT),
            "handled": mechanism.get("handled") is True,
        },
        "stacktrace": {"frames": frames},
    }


def _is_event_id(value: Any) -> bool:
    return isinstance(value, str) and _EVENT_ID.fullmatch(value) is not None


def _timestamp(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, UTC).isoformat()
    if isinstance(value, str) and value:
        return _text(value, SHORT)
    return datetime.now(UTC).isoformat()


def _runtime(contexts: Any) -> dict[str, str] | None:
    runtime = contexts.get("runtime") if isinstance(contexts, dict) else None
    if not isinstance(runtime, dict):
        return None
    out = {
        k: _text(runtime[k], SHORT) for k in ("name", "version") if isinstance(runtime.get(k), str)
    }
    return out or None


def _replay(request: Any) -> Replay | None:
    if not isinstance(request, dict):
        return None
    method = str(request.get("method") or "").upper()
    url = request.get("url")
    if method not in METHODS or not isinstance(url, str) or len(url) > PATH:
        return None
    path = urlsplit(url).path
    if not path.startswith("/") or ".." in path or "//" in path or _CONTROL.search(path):
        return None
    query = request.get("query_string") or ""
    if not isinstance(query, str) or len(query) > MAX_QUERY or _CONTROL.search(query):
        return None
    body = request.get("data")
    if body is not None:
        if not isinstance(body, (dict, list)):
            return None
        if len(json.dumps(body)) > MAX_BODY:
            return None
    return Replay(method, path, query, body)


def innermost_app_frame(payload: dict[str, Any]) -> dict[str, Any] | None:
    """The last in-app frame of the raised exception (the last value), else of any value."""
    for value in reversed(payload["exception"]["values"]):
        app = [f for f in value["stacktrace"]["frames"] if f["in_app"]]
        if app:
            frame: dict[str, Any] = app[-1]
            return frame
    return None


def fingerprint_of(kind: str, frame: dict[str, Any]) -> str:
    """Exception type and the innermost in-app file and function: one incident per pair."""
    return f"{kind}@{frame['filename']}:{frame['function']}"[:200]


def convert(event: Any) -> Crash:
    """The crash payload and replay for one Sentry event; `EventRejected` if it has none."""
    if not isinstance(event, dict):
        raise EventRejected("the event is not an object")
    exception = event.get("exception")
    raw_values = exception.get("values") if isinstance(exception, dict) else None
    if not isinstance(raw_values, list):
        raise EventRejected("the event has no exception")
    values = [v for v in map(_value, filter(lambda v: isinstance(v, dict), raw_values)) if v]
    values = values[-MAX_VALUES:]
    if not values:
        raise EventRejected("no in-app frame in a library source file")

    event_id = event.get("event_id")
    level = event.get("level")
    release = event.get("release")
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "synthetic": False,
        "event_id": event_id if _is_event_id(event_id) else uuid.uuid4().hex,
        "platform": "python",
        "level": level if level in LEVELS else "error",
        "exception": {"values": values},
        "timestamp": _timestamp(event.get("timestamp")),
    }
    if isinstance(release, str) and release:
        payload["release"] = _text(release, SHORT)
    if isinstance(event.get("environment"), str):
        payload["environment"] = _text(event["environment"], SHORT)
    runtime = _runtime(event.get("contexts"))
    if runtime:
        payload["contexts"] = {"runtime": runtime}
    try:
        payload = check_payload(payload)
    except ValueError as exc:  # PayloadRejected: the rebuilt payload must pass the strict check
        raise EventRejected(str(exc)[:500]) from None

    frame = innermost_app_frame(payload)
    assert frame is not None  # every kept value has an in-app frame
    raised = values[-1]
    return Crash(
        payload=payload,
        replay=_replay(event.get("request")),
        fingerprint=fingerprint_of(raised["type"], frame),
        exception_type=raised["type"],
        message=raised["value"],
        file=frame["filename"],
        function=frame["function"],
        lineno=frame["lineno"],
        release_sha=release if isinstance(release, str) and _SHA.fullmatch(release) else None,
    )
