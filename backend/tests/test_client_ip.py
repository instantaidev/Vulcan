"""SEC-004 (9 Dec 2026): rate limits key on the real caller, not on the leftmost (client-written) X-Forwarded-For."""

from types import SimpleNamespace as NS

import pytest

from app import config
from app.auth.deps import client_ip

LB, GFE = "34.111.211.148", "35.191.10.20"


def req(xff=None, peer="169.254.1.1"):
    return NS(headers={"x-forwarded-for": xff} if xff is not None else {}, client=NS(host=peer))


@pytest.fixture(autouse=True)
def proxies(monkeypatch):
    monkeypatch.setattr(config, "IP_TRUSTED_PROXIES", "34.111.211.148/32,35.191.0.0/16,130.211.0.0/22")


def test_a_spoofed_leftmost_entry_is_ignored():
    # the attacker sends "X-Forwarded-For: <office ip>"; the load balancer appends the real client, then itself
    assert client_ip(req(f"203.0.113.7, 198.51.100.9, {LB}"), True) == "198.51.100.9"
    assert client_ip(req(f"1.2.3.4, 5.6.7.8, 198.51.100.9, {GFE}"), True) == "198.51.100.9"


def test_direct_request_without_proxy_entries():
    assert client_ip(req("198.51.100.9"), True) == "198.51.100.9"


def test_no_header_or_proxy_trust_off_uses_the_peer():
    assert client_ip(req(), True) == "169.254.1.1"
    assert client_ip(req("198.51.100.9"), False) == "169.254.1.1"


def test_malformed_header_falls_back_to_the_peer():
    assert client_ip(req("not-an-ip, 198.51.100.9junk"), True) == "169.254.1.1"


def test_ipv4_mapped_addresses_are_normalised():
    assert client_ip(req("::ffff:198.51.100.9"), True) == "198.51.100.9"
