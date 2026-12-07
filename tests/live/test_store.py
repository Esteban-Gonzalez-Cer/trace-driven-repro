"""The Supabase store (against a fake REST server) and the uptime monitor."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tracerepro.live.cleanup import Cleanup
from tracerepro.live.store import (
    MemoryStore,
    Repo,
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
    fake = FakeRest([{"id": 4, "fingerprint": "f", "status": "new", "event_count": 2,
                      "project_id": 3}])  # fmt: skip
    incident = supabase(fake).find_incident(3, "KeyError@shop/a.py:f")
    assert incident is not None and incident.id == 4 and incident.release_sha is None
    [request] = fake.requests
    assert str(request.url).startswith("https://abcdefghijklmnop.supabase.co/rest/v1/incidents?")
    assert request.url.params["fingerprint"] == "eq.KeyError@shop/a.py:f"
    assert request.url.params["project_id"] == "eq.3" and incident.project_id == 3
    assert request.headers["apikey"] == SECRET and "authorization" not in request.headers


def test_writes_ask_for_what_they_need():
    fake = FakeRest([{"id": 9, "fingerprint": "f", "status": "new", "event_count": 1,
                      "project_id": 1}])  # fmt: skip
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
    return UptimeMonitor(store, url, 1, transport=httpx.MockTransport(handler)), store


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
    assert row["project_id"] == 1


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


PROJECT_ROW = {
    "id": 2, "name": "shop", "repo_id": 77, "branch": "main", "python_version": "3.12",
    "lock_file": "requirements.lock", "server_kind": "wsgi", "app_module": "shop.app:app",
    "health_path": "/up", "public_url": "https://shop.example.com", "status": "checking",
    "github_repos": {"full_name": "owner/shop", "installation_id": 5, "private": True},
}  # fmt: skip


def test_projects_come_with_their_repository():
    fake = FakeRest([PROJECT_ROW])
    [project] = supabase(fake).projects("checking")
    assert (project.full_name, project.installation_id, project.private) == ("owner/shop", 5, True)
    assert (project.server_kind, project.app_module, project.health_path) == (
        "wsgi",
        "shop.app:app",
        "/up",
    )
    assert fake.requests[0].url.params["status"] == "eq.checking"
    with pytest.raises(StoreError, match="bad project status"):
        supabase(fake).projects("deleted")


def test_a_project_status_is_written_with_its_message():
    fake = FakeRest()
    supabase(fake).set_project_status(2, "error", "x" * 2000)
    body = json.loads(fake.requests[0].content)
    assert body["status"] == "error" and len(body["status_message"]) == 1000
    assert fake.requests[0].url.params["id"] == "eq.2"


def test_repos_are_replaced_but_a_used_one_is_kept():
    class Rest(FakeRest):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            reply = [PROJECT_ROW] if request.url.path.endswith("/projects") else []
            return httpx.Response(200, json=reply)

    fake = Rest()
    supabase(fake).replace_repos([Repo(88, "owner/blog", "owner", False, "main", 5)])
    upsert, _projects, delete = fake.requests
    assert upsert.method == "POST" and json.loads(upsert.content)[0]["repo_id"] == 88
    assert upsert.headers["prefer"].startswith("resolution=merge-duplicates")
    assert delete.method == "DELETE" and delete.url.params["repo_id"] == "not.in.(77,88)"


def test_raw_events_are_read_in_order_and_deleted_one_by_one():
    fake = FakeRest([{"id": 5, "project_id": 2, "event": {"a": 1}},
                     {"id": 6, "project_id": 2, "event": "not an object"}])  # fmt: skip
    store = supabase(fake)
    first, second = store.pending_raw_events()
    assert (first.id, first.project_id, first.event) == (5, 2, {"a": 1})
    assert second.event == {}  # handed on to be rejected, then deleted
    store.delete_raw_event(5)
    assert fake.requests[-1].method == "DELETE" and fake.requests[-1].url.params["id"] == "eq.5"


def test_a_report_too_deep_to_read_does_not_block_the_queue():
    # Python's JSON reader gives up on deep nesting (RecursionError). The batch is then read
    # one report at a time: the unreadable one is handed on as {} (rejected, then deleted)
    # and the others still come through.
    deep = "[" * 5000 + "]" * 5000
    good = '{"exception": {"values": []}}'

    def rest(request: httpx.Request) -> httpx.Response:
        select = request.url.params["select"]
        if select == "id,project_id,event":
            body = (
                f'[{{"id": 1, "project_id": 3, "event": {deep}}}, '
                f'{{"id": 2, "project_id": 3, "event": {good}}}]'
            )
        elif select == "id,project_id":
            body = '[{"id": 1, "project_id": 3}, {"id": 2, "project_id": 3}]'
        elif request.url.params["id"] == "eq.1":
            body = f'[{{"event": {deep}}}]'
        else:
            body = f'[{{"event": {good}}}]'
        return httpx.Response(200, text=body, headers={"content-type": "application/json"})

    store = SupabaseStore(URL, SECRET, transport=httpx.MockTransport(rest))
    first, second = store.pending_raw_events()
    assert (first.id, first.event) == (1, {})
    assert (second.id, second.event) == (2, {"exception": {"values": []}})


def test_incidents_since_counts_one_project():
    fake = FakeRest([{"id": 1}, {"id": 2}])
    assert supabase(fake).incidents_since(4, "2026-12-06T00:00:00+00:00") == 2
    params = fake.requests[-1].url.params
    assert params["project_id"] == "eq.4" and params["first_seen"].startswith("gte.")


def test_memory_store_keeps_incidents_apart_per_project():
    store = MemoryStore()
    a = store.add_project(Repo(1, "owner/a", "owner", False, "main", 5))
    b = store.add_project(Repo(2, "owner/b", "owner", False, "main", 5))
    store.create_incident({"project_id": a, "fingerprint": "f"})
    store.create_incident({"project_id": b, "fingerprint": "f"})
    assert store.find_incident(a, "f") != store.find_incident(b, "f")
    with pytest.raises(StoreError, match="no such project"):
        store.create_incident({"project_id": 99, "fingerprint": "f"})


def test_cleanup_calls_the_database_function():
    fake = FakeRest({"uptime_checks": 3, "ingest_minutes": 0, "commands": 1, "raw_events": 0})
    assert supabase(fake).prune_old_rows()["uptime_checks"] == 3
    [request] = fake.requests
    assert (request.method, request.url.path) == ("POST", "/rest/v1/rpc/prune_old_rows")


def test_the_hourly_cleanup_survives_a_store_failure():
    class Down(MemoryStore):
        def prune_old_rows(self) -> dict[str, int]:
            raise StoreError("down")

    assert Cleanup(Down()).run_once() is None
    assert Cleanup(MemoryStore()).run_once() == {}
