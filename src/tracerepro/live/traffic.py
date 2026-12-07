"""The traffic simulator: pretend shoppers for the bookstore demo app running on this Mac.

Started and stopped from the dashboard (`traffic_start` / `traffic_stop`). It sends ordinary
shop requests (browse, search, carts, discount codes, checkout, order history), with the
variety real users have: page numbers past the end, genres with no books, codes typed in lower
case. Some of those reach the demo's planted bugs, which is the point: the crashes go to the
project's DSN like any real crash.

It only ever talks to the app on this Mac (`http://127.0.0.1:<port>`, from `--health-url`) and
only for that one project, so it can never send automated load to someone's real site. It
sends about one request every 1.5 seconds, never follows a redirect, and stops by itself after
10 minutes.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from tracerepro.live.uptime import LOOPBACK_HOSTS

log = logging.getLogger(__name__)

PACE = 1.5
RUN_FOR = 600.0
TIMEOUT = 3.0
ONLY_HERE = "the traffic simulator runs only for the demo app on this Mac"

SEARCHES = ["glass", "river", "northern", "salt", "orchard", "garden", "novel", "light"]
GENRES = ["fiction", "travel", "home", "science", "poetry"]
CODES = ["WELCOME10", "BOOKWORM15", "welcome10", "Bookworm15", "SPRING5"]
SINCE = ["2020-01-01", "2026-11-01", "2026-12-01T09:00:00"]
BOOK_IDS = range(1, 13)


def local_base(health_url: str) -> str:
    """`http://127.0.0.1:<port>` from the local app's health URL; anything else is refused."""
    parts = urlsplit(health_url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS or parts.port is None:
        raise ValueError("the traffic simulator only talks to http://127.0.0.1:<port>")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"http://{host}:{parts.port}"


Step = Callable[["Shopper"], None]


class Shopper:
    """One pretend visit: a few requests that build on each other (a cart, then checkout)."""

    def __init__(self, http: httpx.Client, rng: random.Random) -> None:
        self.http = http
        self.rng = rng
        self.cart: int | None = None

    def get(self, path: str, **params: Any) -> httpx.Response:
        return self.http.get(path, params=params or None)

    def post(self, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        return self.http.post(path, json=body)

    def browse(self) -> None:
        if self.rng.random() < 0.3:
            self.get("/books", genre=self.rng.choice(GENRES))
        else:
            self.get("/books", page=self.rng.randint(1, 4), size=5)

    def look_at_book(self) -> None:
        self.get(f"/books/{self.rng.choice(BOOK_IDS)}")

    def search(self) -> None:
        self.get("/search", q=self.rng.choice(SEARCHES))

    def new_cart(self) -> None:
        reply = self.post("/carts")
        cart = reply.json().get("cart_id") if reply.status_code == 201 else None
        self.cart = cart if isinstance(cart, int) else None

    def add_books(self) -> None:
        if self.cart is None:
            self.new_cart()
        if self.cart is not None:
            for _ in range(self.rng.randint(1, 2)):
                item = {"book_id": self.rng.choice(BOOK_IDS), "quantity": self.rng.randint(1, 2)}
                self.post(f"/carts/{self.cart}/items", item)

    def view_cart(self) -> None:
        if self.cart is None:
            self.new_cart()
        if self.cart is not None:
            self.get(f"/carts/{self.cart}")

    def use_code(self) -> None:
        if self.cart is not None:
            self.post(f"/carts/{self.cart}/discount", {"code": self.rng.choice(CODES)})

    def check_out(self) -> None:
        if self.cart is not None:
            self.post(f"/checkout/{self.cart}")
            self.cart = None

    def order_history(self) -> None:
        self.get("/orders", since=self.rng.choice(SINCE))


# (step, weight): browsing is common, checking out less so.
STEPS: list[tuple[Step, int]] = [
    (Shopper.browse, 6),
    (Shopper.look_at_book, 5),
    (Shopper.search, 4),
    (Shopper.add_books, 4),
    (Shopper.view_cart, 2),
    (Shopper.use_code, 2),
    (Shopper.check_out, 2),
    (Shopper.order_history, 1),
]


class TrafficSimulator:
    """Start and stop pretend shoppers for one project's app on this Mac."""

    def __init__(
        self,
        health_url: str,
        project_id: int,
        *,
        pace: float = PACE,
        run_for: float = RUN_FOR,
        transport: httpx.BaseTransport | None = None,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base = local_base(health_url)
        self.project_id = project_id
        self.pace = pace
        self.run_for = run_for
        self.rng = rng or random.Random()
        self.clock = clock
        self._http = httpx.Client(base_url=self.base, timeout=TIMEOUT, follow_redirects=False,
                                  transport=transport)  # fmt: skip
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None
        self.sent = 0

    @property
    def running(self) -> bool:
        return self._stop is not None and not self._stop.is_set()

    def start(self, project_id: int) -> str:
        if project_id != self.project_id:
            return ONLY_HERE
        with self._lock:
            if self.running:
                return "traffic is already running"
            stop = threading.Event()
            self._stop = stop
        threading.Thread(target=self._run, args=(stop,), daemon=True).start()
        return f"traffic started (stops by itself after {round(self.run_for / 60)} minutes)"

    def stop(self, project_id: int) -> str:
        if project_id != self.project_id:
            return ONLY_HERE
        with self._lock:
            if not self.running:
                return "traffic is not running"
            assert self._stop is not None
            self._stop.set()
        return "traffic stopped"

    def step(self, shopper: Shopper) -> None:
        """One request (or a short run of them), errors and all: a crash is a 500, not ours."""
        steps, weights = zip(*STEPS, strict=True)
        action = self.rng.choices(steps, weights=weights)[0]
        try:
            action(shopper)
        except Exception as exc:  # an odd reply must not end the simulator
            log.debug("traffic: %s", type(exc).__name__)
        self.sent += 1

    def _run(self, stop: threading.Event) -> None:
        log.info("traffic: started against %s", self.base)
        until = self.clock() + self.run_for
        shopper = Shopper(self._http, self.rng)
        while not stop.is_set() and self.clock() < until:
            if self.rng.random() < 0.15:
                shopper = Shopper(self._http, self.rng)
            self.step(shopper)
            stop.wait(self.pace)
        stop.set()
        log.info("traffic: stopped after %d requests", self.sent)
