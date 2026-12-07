"""Sentry events into crash payloads: the shape the benchmark measured, nothing more."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from tracerepro.live.payload_check import VALUE, check_payload
from tracerepro.live.sentry_event import EventRejected, convert

SHA = "ab" * 20


def app_frame(**over: Any) -> dict[str, Any]:
    frame = {
        "filename": "shop/pricing.py",
        "abs_path": "/app/shop/pricing.py",
        "module": "shop.pricing",
        "function": "discount_for",
        "lineno": 12,
        "colno": 4,
        "in_app": True,
        "pre_context": [f"line {i}" for i in range(8)],
        "context_line": "    return DISCOUNTS[code]",
        "post_context": [f"after {i}" for i in range(8)],
        "vars": {"code": "'welcome10'"},
        "data": {"client_sdk": "x"},
    }
    frame.update(over)
    return frame


def lib_frame(name: str = "starlette/routing.py", **over: Any) -> dict[str, Any]:
    frame = {"filename": name, "function": "handle", "lineno": 3, "in_app": False,
             "vars": {"scope": "{'headers': [('authorization', 'Bearer t')]}"},
             "context_line": "await app(scope)"}  # fmt: skip
    frame.update(over)
    return frame


def event(*frames: dict[str, Any], **over: Any) -> dict[str, Any]:
    data = {
        "event_id": "c" * 32,
        "level": "error",
        "platform": "python",
        "timestamp": 1_764_800_000.5,
        "release": SHA,
        "environment": "demo",
        "server_name": "shop",
        "tags": {"x": "y"},
        "breadcrumbs": {"values": []},
        "contexts": {"runtime": {"name": "CPython", "version": "3.12.8", "build": "..."}},
        "request": {
            "method": "post",
            "url": "http://shop/carts/1/discount",
            "query_string": "a=1",
            "data": {"code": "welcome10"},
        },
        "exception": {
            "values": [
                {
                    "type": "KeyError",
                    "value": "'welcome10'",
                    "module": None,
                    "mechanism": {"type": "starlette", "handled": False, "exception_id": 0},
                    "stacktrace": {"frames": list(frames) or [lib_frame(), app_frame()]},
                }
            ]
        },
    }
    data.update(over)
    return data


def frames_of(crash: Any) -> list[dict[str, Any]]:
    return crash.payload["exception"]["values"][-1]["stacktrace"]["frames"]


def test_an_event_becomes_a_schema_2_payload():
    crash = convert(event())
    assert check_payload(crash.payload) == crash.payload
    assert set(crash.payload) == {
        "schema_version",
        "synthetic",
        "event_id",
        "platform",
        "level",
        "exception",
        "timestamp",
        "release",
        "environment",
        "contexts",
    }
    assert crash.payload["synthetic"] is False and crash.payload["contexts"] == {
        "runtime": {"name": "CPython", "version": "3.12.8"}}  # fmt: skip
    [value] = crash.payload["exception"]["values"]
    assert value["module"] == "builtins"
    assert value["mechanism"] == {"type": "starlette", "handled": False}
    [frame] = value["stacktrace"]["frames"]  # the framework frame before it is dropped
    assert set(frame) == {"filename", "function", "lineno", "in_app", "pre_context",
                          "context_line", "post_context", "vars"}  # fmt: skip
    assert frame["pre_context"] == [f"line {i}" for i in range(3, 8)]
    assert frame["post_context"] == [f"after {i}" for i in range(5)]
    assert crash.fingerprint == "KeyError@shop/pricing.py:discount_for"
    assert crash.release_sha == SHA and crash.lineno == 12


def test_frames_after_the_app_keep_only_their_place():
    crash = convert(event(app_frame(), lib_frame("_strptime.py", function="_strptime")))
    _app, stdlib = frames_of(crash)
    assert stdlib == {"filename": "_strptime.py", "function": "_strptime", "lineno": 3,
                      "in_app": False}  # fmt: skip
    assert crash.fingerprint.endswith("shop/pricing.py:discount_for")


def test_an_absolute_filename_is_rebuilt_from_the_module():
    crash = convert(event(app_frame(filename="/app/shop/pricing.py")))
    assert frames_of(crash)[0]["filename"] == "shop/pricing.py"
    pkg = app_frame(filename="/x/shop/__init__.py", abs_path="/x/shop/__init__.py", module="shop")
    assert frames_of(convert(event(pkg)))[0]["filename"] == "shop/__init__.py"


@pytest.mark.parametrize(
    "frame",
    [
        app_frame(filename="tests/test_shop.py", module="tests.test_shop"),
        app_frame(filename="/usr/lib/python3.12/json.py", module="../etc"),
        app_frame(filename="shop/../../etc/passwd", module=None),
    ],
)
def test_a_frame_that_is_not_library_source_is_never_in_app(frame):
    with pytest.raises(EventRejected, match="no in-app frame"):
        convert(event(lib_frame(), frame))


def test_text_is_cleaned_and_cut():
    long_value = "x" * (VALUE + 50)
    crash = convert(event(app_frame(vars={
        "a": long_value, "b": "obj at 0x7f00deadbeef", "c": "bell\x07",
        "d": {"k": "'v'", "n": None}, "e": ["1", 2], "f" * 300: "dropped"})))  # fmt: skip
    got = frames_of(crash)[0]["vars"]
    assert len(got["a"]) == VALUE
    assert got["b"] == "obj at 0x…" and got["c"] == "bell?"
    assert got["d"] == "{'k': 'v', 'n': None}" and got["e"] == "[1, 2]"
    assert "f" * 300 not in got


def test_chained_exceptions_keep_those_with_app_frames():
    data = event()
    cause = {"type": "ValueError", "value": "inner", "stacktrace": {"frames": [lib_frame()]}}
    data["exception"]["values"].insert(0, cause)
    assert [v["type"] for v in convert(data).payload["exception"]["values"]] == ["KeyError"]


@pytest.mark.parametrize(
    "broken",
    [
        None,
        {},
        {"exception": {"values": "x"}},
        {"exception": {"values": [{"type": "Bad Type!", "stacktrace": {"frames": [app_frame()]}}]}},
        {"exception": {"values": [{"type": "KeyError", "stacktrace": {"frames": "x"}}]}},
    ],
)
def test_malformed_events_are_rejected(broken):
    with pytest.raises(EventRejected):
        convert(broken)


def test_replay_keeps_only_a_safe_request():
    replay = convert(event()).replay
    assert replay is not None
    assert replay.to_dict() == {"method": "POST", "path": "/carts/1/discount", "query": "a=1",
                                "body": {"code": "welcome10"}}  # fmt: skip
    for request in (
        {"method": "TRACE", "url": "http://shop/x"},
        {"method": "GET", "url": "http://shop/../admin"},
        {"method": "POST", "url": "http://shop/x", "data": "password=raw"},
        {"method": "POST", "url": "http://shop/x", "data": {"big": "x" * 20_000}},
        {"method": "GET", "url": "http://shop/x", "query_string": "a\x00b"},
        "nope",
    ):
        assert convert(event(request=request)).replay is None


def test_odd_top_level_values_get_safe_defaults():
    crash = convert(event(event_id="NOT-AN-ID", level="loud", release="v1.2", timestamp=None))
    assert len(crash.payload["event_id"]) == 32 and crash.payload["level"] == "error"
    assert crash.release_sha is None and crash.payload["release"] == "v1.2"


def test_a_payload_converts_to_itself():
    """A saved payload is read back through `convert` (after a restart): it must not change."""
    crash = convert(event(lib_frame(), app_frame(), lib_frame("_strptime.py")))
    again = convert(copy.deepcopy(crash.payload))
    assert again.payload == crash.payload and again.fingerprint == crash.fingerprint


def test_the_summary_is_short():
    summary = convert(event(app_frame(vars={"v": "y" * 4000}))).summary()
    assert summary["frame"]["vars"]["v"] == "y" * 300
    assert summary["request"] == {"method": "POST", "path": "/carts/1/discount"}
    assert summary["exception"] == "KeyError" and summary["release"] == SHA


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("discount_for", "discount_for"),
        ("Cart.summary", "Cart.summary"),
        ("<module>", "<module>"),
        ("<lambda>", "<lambda>"),
        ("x`\n\n<img src=https://evil.example/p>\n[link](https://evil.example)", "?"),
        ("a b", "?"),
        ("f" * 1000, "?"),
        (None, "?"),
    ],
)
def test_function_names_must_look_like_python(name, kept):
    # The name is sender-controlled; it reaches the incident key and the draft PR's text.
    crash = convert(event(app_frame(function=name)))
    assert crash.function == kept
