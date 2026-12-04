"""Uptime for deployed servers (C4): only public https hosts, never private machines (SSRF)."""

from __future__ import annotations

import ssl
from typing import Any

import pytest

from tracerepro.live.store import MemoryStore, Repo
from tracerepro.live.uptime import PublicUptime, UnsafeAddress, is_public, public_target

PUBLIC = "93.184.216.34"


def store(**fields: Any) -> MemoryStore:
    s = MemoryStore()
    s.add_project(Repo(77, "owner/shop", "owner", False, "main", 5),
                  public_url="https://shop.example.com", **fields)  # fmt: skip
    s.set_project_status(1, "ready", "")
    return s


def monitor(s: MemoryStore, addresses: list[str], status: int | Exception = 200,
            **kw: Any) -> tuple[PublicUptime, list[tuple[str, str, str]]]:  # fmt: skip
    fetched: list[tuple[str, str, str]] = []

    def fetch(host: str, address: str, path: str, timeout: float) -> int:
        fetched.append((host, address, path))
        if isinstance(status, Exception):
            raise status
        return status

    return PublicUptime(s, resolver=lambda host: addresses, fetch=fetch, **kw), fetched


def checks(s: MemoryStore) -> list[tuple[bool, int | None, str | None]]:
    return [(c["ok"], c["status_code"], c["error"]) for c in s.uptime]


def test_a_public_server_is_checked_on_its_health_path():
    s = store(health_path="/up")
    m, fetched = monitor(s, [PUBLIC])
    m.check_once()
    assert fetched == [("shop.example.com", PUBLIC, "/up")]  # connects to the checked address
    assert checks(s) == [(True, 200, None)]


@pytest.mark.parametrize("status", [204, 299])
def test_any_2xx_is_up(status):
    s = store()
    monitor(s, [PUBLIC], status)[0].check_once()
    assert checks(s)[0][0] is True


@pytest.mark.parametrize("status", [301, 302, 404, 500, 503])
def test_anything_else_is_down_and_redirects_are_not_followed(status):
    s = store()
    m, fetched = monitor(s, [PUBLIC], status)
    m.check_once()
    assert checks(s) == [(False, status, f"HTTP {status}")] and len(fetched) == 1


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254", "100.64.0.1",
     "0.0.0.0", "::1", "fe80::1", "fd00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "224.0.0.1",
     "ff0e::1", "240.0.0.1"],
)  # fmt: skip
def test_private_and_internal_addresses_are_never_contacted(address):
    s = store()
    m, fetched = monitor(s, [PUBLIC, address])  # one bad address is enough to refuse
    m.check_once()
    assert fetched == [] and checks(s) == [
        (False, None, "the host name resolves to a non-public address")
    ]
    assert not is_public(address)


@pytest.mark.parametrize(
    "url",
    ["http://shop.example.com", "https://127.0.0.1", "https://shop.example.com:8443",
     "https://user@shop.example.com", "https://shop.example.com/x", "https://localhost",
     "https://printer.local", "https://db.internal", "https://shop.example.com?x=1",
     "ftp://shop.example.com", "https://[::1]"],
)  # fmt: skip
def test_only_plain_https_host_names_are_checked(url):
    with pytest.raises(UnsafeAddress):
        public_target(url, "/health")


@pytest.mark.parametrize("path", ["health", "/../admin", "//evil", "/a?b", "/a b"])
def test_odd_health_paths_are_refused(path):
    with pytest.raises(UnsafeAddress):
        public_target("https://shop.example.com", path)


def test_tls_and_network_failures_are_down_not_crashes():
    for failure, why in [(ssl.SSLCertVerificationError("bad"), "the TLS certificate was refused"),
                         (TimeoutError("slow"), "TimeoutError")]:  # fmt: skip
        s = store()
        monitor(s, [PUBLIC], failure)[0].check_once()
        assert checks(s) == [(False, None, why)]
    s = store()
    monitor(s, [])[0].check_once()
    assert checks(s) == [(False, None, "the host name does not resolve")]


def test_only_ready_projects_and_not_the_locally_checked_one():
    s = store()
    s.add_project(Repo(78, "owner/blog", "owner", False, "main", 5))  # still checking
    m, fetched = monitor(s, [PUBLIC], skip=frozenset({1}))
    m.check_once()
    assert fetched == []
    m, fetched = monitor(s, [PUBLIC])
    m.check_once()
    assert len(fetched) == 1
