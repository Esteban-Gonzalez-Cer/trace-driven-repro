"""The Supabase store (against a fake REST server) and the uptime monitor."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tracerepro.live.store import (
    MemoryStore,
    StoreError,
    SupabaseStore,
    check_project_url,
)
from tracerepro.live.uptime import UptimeMonitor, check_health_url

SECRET = "sb_secret_" + "s" * 30
URL = "https://abcdefghijklmnop.supabase.co"


class FakeRest:
    def __init__(self, reply: Any = None, status: int = 200) -> None:
        self.requests: list[httpx.Request] = []
        self.reply = reply if reply is not None else []
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=self.reply)


def supabase(fake: FakeRest) -> SupabaseStore:
    return SupabaseStore(URL, SECRET, transport=httpx.MockTransport(fake))


def test_the_key_goes_only_in_the_apikey_header():
    fake = FakeRest([{"id": 4, "fingerprint": "f", "status": "new", "event_count": 2}])
    incident = supabase(fake).find_incident("KeyError@shop/a.py:f")
    assert incident is not None and incident.id == 4 and incident.release_sha is None
    [request] = fake.requests
    assert str(request.url).startswith("https://abcdefghijklmnop.supabase.co/rest/v1/incidents?")
    assert request.url.params["fingerprint"] == "eq.KeyError@shop/a.py:f"
    assert request.headers["apikey"] == SECRET and "authorization" not in request.headers


def test_writes_ask_for_what_they_need():
    fake = FakeRest([{"id": 9, "fingerprint": "f", "status": "new", "event_count": 1}])
    store = supabase(fake)
    assert store.create_incident({"fingerprint": "f"}).id == 9
    store.add_event(9, "detected", "info", "m" * 3000, {"a": 1})
    store.update_incident(9, {"status": "fixing"})
    create, event, update = fake.requests
    assert create.headers["prefer"] == "return=representation"
    assert json.loads(event.content)["message"] == "m" * 2000
    assert (update.method, update.url.params["id"]) == ("PATCH", "eq.9")


def test_errors_never_carry_the_key():
    fake = FakeRest({"message": f"bad key {SECRET}"}, status=401)
    with pytest.raises(StoreError) as info:
        supabase(fake).pending_commands()
    assert SECRET not in str(info.value) and "<secret>" in str(info.value)


def test_redirects_are_not_followed():
    def moved(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    store = SupabaseStore(URL, SECRET, transport=httpx.MockTransport(moved))
    with pytest.raises(StoreError, match="HTTP 302"):
        store.fix_jobs_since("2026-12-04T00:00:00+00:00")


def test_bad_values_are_refused_before_sending():
    store = supabase(FakeRest())
    with pytest.raises(StoreError, match="unknown fields"):
        store.update_incident(1, {"fingerprint": "x"})
    with pytest.raises(StoreError, match="bad incident status"):
        store.update_incident(1, {"status": "deleted"})
    with pytest.raises(StoreError, match="bad timeline step"):
        store.add_event(1, "Drop Table", "info")
    with pytest.raises(StoreError, match="bad job state"):
        MemoryStore().update_fix_job(1, {"state": "done"})


@pytest.mark.parametrize(
    ("url", "base"),
    [
        (URL, f"{URL}/rest/v1"),
        (URL + "/", f"{URL}/rest/v1"),
        ("http://127.0.0.1:54321", "http://127.0.0.1:54321/rest/v1"),
    ],
)
def test_project_urls(url, base):
    assert check_project_url(url) == base


@pytest.mark.parametrize(
    "url",
    [
        "http://abcdefghijklmnop.supabase.co",
        "https://abcdefghijklmnop.supabase.co.evil.example",
        "https://evil.example",
        "https://user:pw@abcdefghijklmnop.supabase.co",
        "https://abcdefghijklmnop.supabase.co/rest/v1",
        "https://abcdefghijklmnop.supabase.co:8443",
        "http://10.0.0.5:54321",
    ],
)
def test_other_urls_are_refused(url):
    with pytest.raises(StoreError):
        check_project_url(url)


def test_only_a_secret_key_is_taken(tmp_path: Path):
    with pytest.raises(StoreError, match="secret key"):
        SupabaseStore(URL, "sb_publishable_" + "p" * 30)
    env = tmp_path / ".env"
    env.write_text(f"SUPABASE_URL={URL}\nSUPABASE_SECRET_KEY={SECRET}\n")
    assert SupabaseStore.from_env_file(env).base == f"{URL}/rest/v1"


def monitor(handler: Any, store: Any = None) -> tuple[UptimeMonitor, MemoryStore]:
    store = store or MemoryStore()
    url = "http://127.0.0.1:8100/health"
    return UptimeMonitor(store, url, transport=httpx.MockTransport(handler)), store


@pytest.mark.parametrize(
    ("reply", "ok", "error"),
    [
        (httpx.Response(200, json={"ok": True}), True, None),
        (httpx.Response(500, json={"detail": "x"}), False, "HTTP 500"),
        (httpx.Response(200, json={"ok": "yes"}), False, "the reply does not say ok"),
        (httpx.Response(200, text="ok"), False, "the reply does not say ok"),
    ],
)
def test_uptime_checks(reply, ok, error):
    check, store = monitor(lambda request: reply)
    assert check.check_once() is ok
    [row] = store.uptime
    assert (row["ok"], row["error"]) == (ok, error) and row["latency_ms"] >= 0


def test_an_unreachable_app_is_down():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    check, store = monitor(refuse)
    assert check.check_once() is False
    assert store.uptime[0]["error"] == "ConnectError" and store.uptime[0]["latency_ms"] is None


def test_a_store_failure_does_not_stop_the_monitor():
    class Down(MemoryStore):
        def add_uptime_check(self, *args: Any) -> None:
            raise StoreError("down")

    check, _ = monitor(lambda request: httpx.Response(200, json={"ok": True}), Down())
    assert check.check_once() is True


@pytest.mark.parametrize(
    "url", ["http://10.0.0.2:8100/health", "https://127.0.0.1/health", "http://127.0.0.1/admin"]
)
def test_the_health_url_is_loopback_only(url):
    with pytest.raises(ValueError):
        check_health_url(url)
