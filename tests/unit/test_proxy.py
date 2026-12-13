"""X-Forwarded-* headers are believed only from trusted proxies (app/proxy.py)."""

import ipaddress

import pytest
from starlette.types import Receive, Scope, Send

from app.config import ConfigError, load_settings
from app.proxy import ProxyHeadersMiddleware, parse_networks


async def _noop_receive() -> dict[str, object]:
    return {"type": "http.request"}


async def _run(
    trusted: str, client: tuple[str, int] | None, headers: list[tuple[str, str]]
) -> Scope:
    seen: dict[str, Scope] = {}

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen["scope"] = scope

    async def send(message: object) -> None:
        pass

    scope: Scope = {
        "type": "http",
        "scheme": "http",
        "client": client,
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
    }
    await ProxyHeadersMiddleware(app, parse_networks(trusted))(scope, _noop_receive, send)
    return seen["scope"]


def _host(scope: Scope) -> str:
    hosts: list[str] = [v.decode() for k, v in scope["headers"] if k == b"host"]
    assert len(hosts) == 1
    return hosts[0]


FORWARDED = [
    ("Host", "127.0.0.1:8000"),
    ("X-Forwarded-Proto", "https"),
    ("X-Forwarded-For", "198.51.100.7"),
    ("X-Forwarded-Host", "pontiac.theold.town"),
]


@pytest.mark.asyncio
async def test_trusted_proxy_headers_are_applied() -> None:
    scope = await _run("127.0.0.1", ("127.0.0.1", 41000), FORWARDED)
    assert scope["scheme"] == "https"
    assert scope["client"] == ("198.51.100.7", 0)
    assert _host(scope) == "pontiac.theold.town"


@pytest.mark.asyncio
async def test_untrusted_client_headers_are_ignored() -> None:
    scope = await _run("127.0.0.1", ("203.0.113.9", 41000), FORWARDED)
    assert scope["scheme"] == "http"
    assert scope["client"] == ("203.0.113.9", 41000)
    assert _host(scope) == "127.0.0.1:8000"


@pytest.mark.asyncio
async def test_no_client_address_is_not_trusted() -> None:
    scope = await _run("127.0.0.1", None, FORWARDED)
    assert scope["scheme"] == "http"


@pytest.mark.asyncio
async def test_spoofed_forwarded_for_entries_are_skipped() -> None:
    # The visitor sent "X-Forwarded-For: 10.9.9.9"; nginx appended their real address.
    headers = [("Host", "theold.town"), ("X-Forwarded-For", "10.9.9.9, 198.51.100.7")]
    scope = await _run("127.0.0.1", ("127.0.0.1", 41000), headers)
    assert scope["client"] == ("198.51.100.7", 0)


@pytest.mark.asyncio
async def test_chain_of_trusted_proxies() -> None:
    headers = [("Host", "x"), ("X-Forwarded-For", "198.51.100.7, 10.0.0.5")]
    scope = await _run("127.0.0.1, 10.0.0.0/8", ("127.0.0.1", 41000), headers)
    assert scope["client"] == ("198.51.100.7", 0)


@pytest.mark.asyncio
async def test_last_proto_and_host_win_and_bad_proto_is_ignored() -> None:
    headers = [
        ("Host", "x"),
        ("X-Forwarded-Proto", "gopher"),
        ("X-Forwarded-Host", "evil.example, admin.theold.town"),
    ]
    scope = await _run("*", ("192.0.2.1", 41000), headers)
    assert scope["scheme"] == "http"
    assert _host(scope) == "admin.theold.town"


def test_parse_networks() -> None:
    assert parse_networks("*") is None
    assert parse_networks("127.0.0.1, ::1,10.0.0.0/8") == [
        ipaddress.ip_network("127.0.0.1"),
        ipaddress.ip_network("::1"),
        ipaddress.ip_network("10.0.0.0/8"),
    ]
    with pytest.raises(ValueError):
        parse_networks("nginx")


def test_bad_forwarded_allow_ips_setting_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "localhost")
    with pytest.raises(ConfigError, match="FORWARDED_ALLOW_IPS"):
        load_settings(None)
