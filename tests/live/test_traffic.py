from __future__ import annotations

import json
import random
import threading

import httpx
import pytest

from tracerepro.live.backend import handlers
from tracerepro.live.incidents import IncidentManager
from tracerepro.live.store import MemoryStore
from tracerepro.live.traffic import ONLY_HERE, Shopper, TrafficSimulator, local_base

HEALTH = "http://127.0.0.1:8100/health"


class FakeShop:
    """A pretend bookstore that records every request and crashes on one of them."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.carts = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.method == "POST" and request.url.path == "/carts":
            self.carts += 1
            return httpx.Response(201, json={"cart_id": self.carts})
        if request.url.path == "/search" and request.url.params.get("q") == "northern":
            return httpx.Response(500, text="Internal Server Error")
        return httpx.Response(200, json={"ok": True})


def simulator(shop: FakeShop, **kw: object) -> TrafficSimulator:
    return TrafficSimulator(HEALTH, 1, transport=httpx.MockTransport(shop),
                            rng=random.Random(7), pace=0, **kw)  # type: ignore[arg-type]  # fmt: skip


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:8100/health",
        "http://example.com:8100/health",
        "http://10.0.0.5:8100/health",
        "http://169.254.169.254:80/health",
        "http://127.0.0.1/health",
    ],
)
def test_only_the_app_on_this_mac(url: str) -> None:
    with pytest.raises(ValueError, match="only talks to"):
        local_base(url)


def test_the_base_address() -> None:
    assert local_base(HEALTH) == "http://127.0.0.1:8100"
    assert local_base("http://[::1]:9000/health") == "http://[::1]:9000"


def test_requests_stay_on_the_local_app_and_never_follow_redirects() -> None:
    shop = FakeShop()
    sim = simulator(shop)
    shopper = Shopper(sim._http, sim.rng)
    for _ in range(300):
        sim.step(shopper)
    assert sim.sent == 300
    where = {(r.url.scheme, r.url.host, r.url.port) for r in shop.seen}
    assert where == {("http", "127.0.0.1", 8100)}
    assert sim._http.follow_redirects is False
    paths = {r.url.path.split("/")[1] for r in shop.seen}
    assert paths >= {"books", "search", "carts", "checkout", "orders"}


def test_shoppers_send_the_requests_real_users_send() -> None:
    shop = FakeShop()
    sim = simulator(shop)
    shopper = Shopper(sim._http, sim.rng)
    for _ in range(500):
        sim.step(shopper)
    sent = [(r.method, r.url.path, dict(r.url.params), r.content) for r in shop.seen]
    assert any(p == "/books" and q.get("genre") == "poetry" for _, p, q, _ in sent)
    assert any(p == "/search" and q.get("q") == "northern" for _, p, q, _ in sent)
    codes = {json.loads(b)["code"] for m, p, _, b in sent if p.endswith("/discount")}
    assert "welcome10" in codes and "WELCOME10" in codes
    assert any(q.get("since", "").count("T") for _, p, q, _ in sent if p == "/orders")
    adds = [json.loads(b) for _, p, _, b in sent if p.endswith("/items")]
    assert adds and all(set(a) == {"book_id", "quantity"} for a in adds)


def test_a_crash_or_a_dead_app_does_not_stop_the_shoppers() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    sim = TrafficSimulator(HEALTH, 1, transport=httpx.MockTransport(down), pace=0)
    shopper = Shopper(sim._http, sim.rng)
    for _ in range(20):
        sim.step(shopper)
    assert sim.sent == 20


def test_start_stop_and_the_time_limit() -> None:
    shop = FakeShop()
    now = [0.0]
    sim = simulator(shop, run_for=5.0, clock=lambda: now[0])
    assert sim.stop(1) == "traffic is not running"
    assert sim.start(1).startswith("traffic started")
    assert sim.start(1) == "traffic is already running"
    assert sim.stop(1) == "traffic stopped"
    assert not sim.running

    ticks = iter(range(1000))
    shop2 = FakeShop()
    sim2 = simulator(shop2, run_for=5.0, clock=lambda: float(next(ticks)))
    assert sim2.start(1).startswith("traffic started")
    deadline = threading.Event()
    for _ in range(100):  # the clock moves one second per look: it stops itself after ~5 steps
        if not sim2.running:
            break
        deadline.wait(0.05)
    assert not sim2.running
    assert 1 <= sim2.sent <= 5


def test_only_the_local_project() -> None:
    sim = simulator(FakeShop())
    assert sim.start(2) == ONLY_HERE
    assert sim.stop(2) == ONLY_HERE
    assert not sim.running


def test_the_dashboard_buttons_reach_the_simulator() -> None:
    store = MemoryStore()
    sim = simulator(FakeShop(), run_for=0.0)
    run = handlers(IncidentManager(store, None), store, None, sim)
    assert run["traffic_start"]({"project_id": 1}, "user-1").startswith("traffic started")
    assert run["traffic_start"]({"project_id": 9}, "user-1") == ONLY_HERE
    none = handlers(IncidentManager(store, None), store, None)
    assert none["traffic_start"]({"project_id": 1}, "user-1") == ONLY_HERE


def test_an_odd_reply_does_not_end_the_simulator() -> None:
    def odd(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json=["not", "an", "object"])  # .get() would fail

    sim = TrafficSimulator(HEALTH, 1, transport=httpx.MockTransport(odd), pace=0)
    shopper = Shopper(sim._http, sim.rng)
    for _ in range(50):
        sim.step(shopper)
    assert sim.sent == 50


def test_dashboard_messages_never_show_this_macs_folders() -> None:
    from pathlib import Path

    from tracerepro.live.jobs import short_message

    error = RuntimeError(f"git clone {Path.home()}/Documents/x.git failed")
    assert str(Path.home()) not in short_message(error) and "~/Documents/x.git" in short_message(
        error
    )
