"""The ingest endpoint, fed by the real Sentry SDK (a capturing transport, no network)."""

from __future__ import annotations

import gzip
import json
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from tracerepro.live.incidents import IncidentManager
from tracerepro.live.ingest import (
    MAX_BYTES,
    EnvelopeError,
    create_ingest_app,
    decode_body,
    event_items,
    sentry_key,
)
from tracerepro.live.payload_check import check_payload
from tracerepro.live.store import MemoryStore

from .test_incidents import demo_store

KEY = "k" * 40
RELEASE = "0123456789abcdef0123456789abcdef01234567"
AUTH = {"X-Sentry-Auth": f"Sentry sentry_key={KEY}, sentry_version=7, sentry_client=test/1"}
TEST_CLIENTS = frozenset({"testclient"})

SHOP = {
    "shopdemo/__init__.py": "",
    "shopdemo/pricing.py": """
        DISCOUNTS = {"WELCOME10": 10}


        def discount_for(code):
            return DISCOUNTS[code]
    """,
    "shopdemo/search.py": """
        def score(book, words):
            return sum(1 for w in words if w in book["subtitle"].lower())
    """,
    "shopdemo/app.py": """
        from fastapi import FastAPI
        from pydantic import BaseModel

        from shopdemo import pricing, search

        app = FastAPI()


        class Code(BaseModel):
            code: str


        @app.post("/carts/{cart_id}/discount")
        def apply_code(cart_id: int, body: Code):
            percent = pricing.discount_for(body.code)
            return {"cart": cart_id, "percent": percent}


        @app.get("/search")
        def find(q: str):
            book = {"title": "Northern Lights", "subtitle": None}
            return {"score": search.score(book, q.split())}
    """,
}


class Capture(Transport):
    def __init__(self, options: dict[str, Any] | None = None) -> None:
        super().__init__(options)
        self.envelopes: list[bytes] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope.serialize())


@pytest.fixture(scope="module")
def shop_path(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("shop")
    for name, text in SHOP.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(textwrap.dedent(text).lstrip())
    sys.path.insert(0, str(root))
    yield root
    sys.path.remove(str(root))
    for name in [m for m in sys.modules if m.split(".")[0] == "shopdemo"]:
        del sys.modules[name]


@pytest.fixture
def shop(shop_path: Path, sdk: Capture) -> ModuleType:
    """The shop app, imported after the SDK starts: its routes must be made once it runs."""
    import shopdemo.app

    return shopdemo.app


@pytest.fixture
def sdk() -> Iterator[Capture]:
    transport = Capture()
    sentry_sdk.init(
        dsn=f"http://{KEY}@127.0.0.1:9/1",
        transport=transport,
        release=RELEASE,
        in_app_include=["shopdemo"],
        server_name="shop",
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": ["incoming_request"],
        },
    )
    yield transport
    sentry_sdk.get_client().close()
    sentry_sdk.init()  # no DSN: the SDK is off for the other tests


def crash(shop: ModuleType, sdk: Capture, kind: str = "discount") -> bytes:
    """Crash the shop through a real request; the SDK's envelope with the event in it."""
    client = TestClient(shop.app, raise_server_exceptions=False)
    headers = {"Authorization": "Bearer SHOP-SECRET", "Cookie": "s=SHOP-SECRET"}
    if kind == "discount":
        reply = client.post("/carts/7/discount", json={"code": "welcome10"}, headers=headers)
    else:
        reply = client.get("/search", params={"q": "northern"}, headers=headers)
    assert reply.status_code == 500
    sentry_sdk.flush(2)
    events = [e for e in sdk.envelopes if b'"type":"event"' in e]
    assert events, "the SDK sent no event"
    return events[-1]


def ingest(tmp_path: Path, **kw: Any) -> tuple[TestClient, IncidentManager, MemoryStore]:
    store = demo_store()
    manager = IncidentManager(store, root=tmp_path / "incidents", background=False)
    app = create_ingest_app(lambda e: manager.receive(e, 1), KEY, clients=TEST_CLIENTS, **kw)
    return TestClient(app), manager, store


def post(client: TestClient, body: bytes, *, compress: bool = True, headers: Any = AUTH,
         path: str = "/api/1/envelope/") -> Any:  # fmt: skip
    data = gzip.compress(body) if compress else body
    extra = {"Content-Encoding": "gzip"} if compress else {}
    return client.post(path, content=data, headers={**headers, **extra})


def test_a_real_sdk_crash_becomes_an_incident(shop, sdk, tmp_path):
    client, _manager, store = ingest(tmp_path)
    reply = post(client, crash(shop, sdk))
    assert reply.status_code == 200, reply.text

    [incident] = store.incidents.values()
    assert incident["fingerprint"] == "KeyError@shopdemo/pricing.py:discount_for"
    assert incident["release_sha"] == RELEASE and incident["file"] == "shopdemo/pricing.py"

    saved = tmp_path / "incidents" / str(incident["id"])
    payload = json.loads((saved / "payload.json").read_text())
    assert check_payload(payload) == payload
    frames = payload["exception"]["values"][-1]["stacktrace"]["frames"]
    assert [(f["filename"], f["function"]) for f in frames] == [
        ("shopdemo/app.py", "apply_code"),
        ("shopdemo/pricing.py", "discount_for"),
    ]
    assert frames[-1]["vars"] == {"code": "'welcome10'"}
    assert frames[-1]["context_line"].strip() == "return DISCOUNTS[code]"
    assert json.loads((saved / "replay.json").read_text()) == {
        "method": "POST", "path": "/carts/7/discount", "query": "", "body": {"code": "welcome10"}
    }  # fmt: skip
    assert "SHOP-SECRET" not in (saved / "payload.json").read_text()
    assert "SHOP-SECRET" not in json.dumps(store.events)

    detected = store.events[0]
    assert detected["step"] == "detected" and detected["details"]["frame"]["lineno"] == 5
    assert store.events[1]["state"] == "skipped"  # no fixer on this backend


def test_the_same_crash_again_only_counts(shop, sdk, tmp_path):
    client, _, store = ingest(tmp_path)
    for _ in range(2):
        assert post(client, crash(shop, sdk)).status_code == 200
    assert post(client, crash(shop, sdk, "search")).status_code == 200
    counts = {r["fingerprint"]: r["event_count"] for r in store.incidents.values()}
    assert counts == {
        "KeyError@shopdemo/pricing.py:discount_for": 2,
        "AttributeError@shopdemo/search.py:<genexpr>": 1,
    }


def test_the_key_and_project_are_checked(shop, sdk, tmp_path):
    client, _, store = ingest(tmp_path)
    body = crash(shop, sdk)
    wrong = {"X-Sentry-Auth": f"Sentry sentry_key={'x' * 40}, sentry_version=7"}
    assert post(client, body, headers=wrong).status_code == 401
    assert post(client, body, headers={}).status_code == 401
    assert post(client, body, path="/api/2/envelope/").status_code == 404
    assert (
        post(client, body, headers={}, path=f"/api/1/envelope/?sentry_key={KEY}").status_code == 200
    )
    assert len(store.incidents) == 1


def test_other_clients_are_refused(tmp_path):
    store = MemoryStore()
    manager = IncidentManager(store, root=tmp_path)
    app = create_ingest_app(lambda e: manager.receive(e, 1), KEY)
    assert TestClient(app).post("/api/1/envelope/", headers=AUTH).status_code == 403


def test_size_is_capped_before_and_after_gzip(tmp_path):
    client, _, _ = ingest(tmp_path)
    assert post(client, b"x" * (MAX_BYTES + 1), compress=False).status_code == 413
    bomb = b'{}\n{"type":"event"}\n' + b" " * (MAX_BYTES * 3)
    assert len(gzip.compress(bomb)) < MAX_BYTES
    assert post(client, bomb).status_code == 413


def test_bad_envelopes_are_refused(tmp_path):
    client, _, store = ingest(tmp_path)
    assert post(client, b"not json\n").status_code == 400
    assert post(client, b'{}\n{"type":"event","length":999}\n{}').status_code == 400
    reply = client.post(
        "/api/1/envelope/", content=b"{}", headers={**AUTH, "Content-Encoding": "br"}
    )
    assert reply.status_code == 415
    assert post(client, b"{}\n" + b'{"type":"session"}\n{}\n' * 51).status_code == 400
    assert not store.incidents


def test_only_event_items_are_read(tmp_path):
    seen: list[dict[str, Any]] = []
    app = create_ingest_app(lambda e: seen.append(e) or "ok", KEY, clients=TEST_CLIENTS)
    event = json.dumps({"event_id": "a" * 32}).encode()
    body = (b'{"event_id":"' + b"a" * 32 + b'"}\n'
            + b'{"type":"session","length":7}\nnot-js!\n'
            + b'{"type":"event","length":' + str(len(event)).encode() + b"}\n" + event + b"\n"
            + b'{"type":"client_report"}\n{broken\n')  # fmt: skip
    assert post(TestClient(app), body).json() == {"id": "a" * 32}
    assert seen == [{"event_id": "a" * 32}]


def test_the_store_endpoint_takes_a_bare_event(shop, sdk, tmp_path):
    client, _, store = ingest(tmp_path)
    envelope = crash(shop, sdk)
    [event] = event_items(envelope)
    reply = post(client, json.dumps(event).encode(), path="/api/1/store/")
    assert reply.status_code == 200 and len(store.incidents) == 1


def test_events_are_rate_limited(tmp_path):
    app = create_ingest_app(lambda e: "ok", KEY, clients=TEST_CLIENTS, per_minute=2)
    client = TestClient(app)
    body = b'{}\n{"type":"event"}\n{}\n'
    assert [post(client, body).status_code for _ in range(3)] == [200, 200, 429]
    assert post(client, body).headers["Retry-After"] == "60"


def test_a_store_failure_is_a_503(tmp_path):
    def broken(event: dict[str, Any]) -> str:
        raise ConnectionError("supabase is down")

    app = create_ingest_app(broken, KEY, clients=TEST_CLIENTS)
    assert post(TestClient(app), b'{}\n{"type":"event"}\n{}\n').status_code == 503


def test_short_keys_are_refused():
    with pytest.raises(ValueError, match="at least"):
        create_ingest_app(lambda e: "ok", "short")


@pytest.mark.parametrize(
    ("header", "query", "expected"),
    [
        ("Sentry sentry_key=abc, sentry_version=7", None, "abc"),
        ("sentry sentry_version=7,sentry_key=abc", None, "abc"),
        ("Bearer abc", None, None),
        (None, "q", "q"),
    ],
)
def test_sentry_key(header, query, expected):
    assert sentry_key(header, query) == expected


def test_decode_body():
    assert decode_body(b"plain", None) == b"plain"
    assert decode_body(gzip.compress(b"zipped"), "gzip") == b"zipped"
    with pytest.raises(EnvelopeError) as info:
        decode_body(b"not gzip", "gzip")
    assert info.value.status == 400
