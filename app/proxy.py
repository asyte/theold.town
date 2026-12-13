"""Trust `X-Forwarded-*` headers from the reverse proxy (nginx), and only from it.

In production nginx terminates HTTPS and passes requests to the app over plain HTTP
on 127.0.0.1. It tells the app what the visitor really used:

- `X-Forwarded-Proto`: `https`, so redirects and absolute links use it;
- `X-Forwarded-For`: the visitor's IP address (for throttling, M1.016);
- `X-Forwarded-Host`: the host the visitor asked for, which chooses the site.

These headers are believed only when the connection comes straight from an address
in `FORWARDED_ALLOW_IPS` (default `127.0.0.1`); from anyone else they are ignored,
so a visitor cannot pretend to be another host or IP address. This middleware is
the only place they are read: uvicorn runs with `--no-proxy-headers`, so the rule is
the same however the app is started. In development there is no proxy and requests
come straight from the browser.
"""

import ipaddress
from collections.abc import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(value: str) -> list[Network] | None:
    """Read a comma-separated list of addresses and networks. `*` (trust every
    address) gives `None`. Raises `ValueError` for anything that is not an address."""
    items = [item.strip() for item in value.split(",") if item.strip()]
    if "*" in items:
        return None
    return [ipaddress.ip_network(item, strict=False) for item in items]


class ProxyHeadersMiddleware:
    def __init__(self, app: ASGIApp, trusted: Iterable[Network] | None) -> None:
        self.app = app
        self.trusted = None if trusted is None else tuple(trusted)

    def is_trusted(self, address: str) -> bool:
        if self.trusted is None:
            return True
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return False
        return any(ip in network for network in self.trusted)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            if client and self.is_trusted(client[0]):
                self._apply(scope)
        await self.app(scope, receive, send)

    def _apply(self, scope: Scope) -> None:
        headers: dict[bytes, str] = {}
        for name, value in scope["headers"]:
            if name in (b"x-forwarded-proto", b"x-forwarded-for", b"x-forwarded-host"):
                # Several headers of one name count as one comma-separated list.
                text = value.decode("latin-1")
                headers[name] = f"{headers[name]},{text}" if name in headers else text

        if proto := _last(headers.get(b"x-forwarded-proto")):
            proto = proto.lower()
            if proto in ("http", "https"):
                if scope["type"] == "websocket":
                    proto = "wss" if proto == "https" else "ws"
                scope["scheme"] = proto

        if forwarded_for := headers.get(b"x-forwarded-for"):
            client = self._client_address(forwarded_for)
            if client:
                scope["client"] = (client, 0)

        if host := _last(headers.get(b"x-forwarded-host")):
            scope["headers"] = [
                (name, value) for name, value in scope["headers"] if name != b"host"
            ] + [(b"host", host.encode("latin-1"))]

    def _client_address(self, forwarded_for: str) -> str | None:
        """The visitor's address: the last one in the list that is not a trusted
        proxy. Earlier entries were written by the visitor and are not believed."""
        addresses = [item.strip() for item in forwarded_for.split(",") if item.strip()]
        for address in reversed(addresses):
            if not self.is_trusted(address):
                return address
        return addresses[0] if addresses else None


def _last(value: str | None) -> str | None:
    """The value the nearest proxy set: the last item of a comma-separated list."""
    if not value:
        return None
    return value.rsplit(",", 1)[-1].strip() or None
