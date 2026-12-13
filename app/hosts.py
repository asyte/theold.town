"""Which site a request is for, worked out from its `Host` header.

One app serves every site under `BASE_DOMAIN` (see docs/design.md, Sites):

| Host                        | Site                           |
| --------------------------- | ------------------------------ |
| `theold.town`               | apex: the homepage             |
| `www.theold.town`           | redirected to the apex         |
| `admin.theold.town`         | admin: the admin panel         |
| `{subdomain}.theold.town`   | municipality, by its subdomain |
| anything else               | unknown: 404 for every page    |

`HostMiddleware` classifies each request and stores the result on
`request.state.site`. A malformed `Host` gets 400. Routers answer only on their own
kind of site by using a route class from `site_route()`; on any other host their
routes do not match, so the request ends in 404. Only `/healthz` answers on every
host, including unknown ones, so a monitor can reach it by IP address.

The `Host` header is the only way the site is chosen, so it also does the job of a
trusted-hosts check. Behind nginx it is the host the visitor asked for, either
passed on directly or through `X-Forwarded-Host` (see `app/proxy.py`).

M1.024 adds the database lookup: whether a municipality subdomain is published.
"""

import ipaddress
import re
from dataclasses import dataclass
from enum import StrEnum

from fastapi import Request, Response
from fastapi.routing import APIRoute
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings

_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_MAX_HOST_LENGTH = 253


class SiteKind(StrEnum):
    APEX = "apex"
    WWW = "www"
    ADMIN = "admin"
    MUNICIPALITY = "municipality"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Site:
    """The site a request is for. `subdomain` is set for a municipality only."""

    kind: SiteKind
    host: str
    port: int | None = None
    subdomain: str | None = None


class MalformedHostError(ValueError):
    """The `Host` header is missing or is not a valid host name."""


def parse_host(header: str | None) -> tuple[str, int | None]:
    """Split a `Host` header into a lowercase host name and an optional port.

    Accepts DNS names (letters, digits and hyphens in labels of at most 63
    characters, one trailing dot allowed), IPv4 addresses and bracketed IPv6
    addresses. Raises `MalformedHostError` for anything else.
    """
    if not header:
        raise MalformedHostError("no Host header")
    value = header.strip().lower()
    port_text: str | None = None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            raise MalformedHostError("unclosed IPv6 address")
        host, rest = value[1:end], value[end + 1 :]
        if rest:
            if not rest.startswith(":"):
                raise MalformedHostError("text after the IPv6 address")
            port_text = rest[1:]
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise MalformedHostError("not an IPv6 address") from None
    else:
        host, colon, port_text_found = value.partition(":")
        if colon:
            port_text = port_text_found
        host = host.removesuffix(".")
        if not host or len(host) > _MAX_HOST_LENGTH:
            raise MalformedHostError("empty or too long")
        if not all(_LABEL.match(label) for label in host.split(".")):
            raise MalformedHostError("not a valid host name")

    port: int | None = None
    if port_text is not None:
        if not port_text.isascii() or not port_text.isdigit() or not 0 < int(port_text) < 65536:
            raise MalformedHostError("not a valid port")
        port = int(port_text)
    return host, port


def classify(host: str, settings: Settings, port: int | None = None) -> Site:
    """Say which site `host` (already parsed by `parse_host`) belongs to."""
    base = settings.base_domain
    if host == base:
        return Site(SiteKind.APEX, host, port)
    if host == f"www.{base}":
        return Site(SiteKind.WWW, host, port)
    if host == settings.admin_host:
        return Site(SiteKind.ADMIN, host, port)
    subdomain = host.removesuffix(f".{base}")
    if subdomain != host and "." not in subdomain:
        return Site(SiteKind.MUNICIPALITY, host, port, subdomain=subdomain)
    return Site(SiteKind.UNKNOWN, host, port)


def resolve_site(header: str | None, settings: Settings) -> Site:
    """Parse and classify a `Host` header. Raises `MalformedHostError`."""
    host, port = parse_host(header)
    return classify(host, settings, port)


def _host_header(scope: Scope) -> str | None:
    for name, value in scope["headers"]:
        if name == b"host":
            return value.decode("latin-1")  # type: ignore[no-any-return]
    return None


class HostMiddleware:
    """Set `request.state.site`; answer a malformed host with 400 and `www.` with a
    redirect to the apex."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        try:
            site = resolve_site(_host_header(scope), self.settings)
        except MalformedHostError:
            response: Response = PlainTextResponse("Bad Request: invalid Host header", 400)
            await response(scope, receive, send)
            return
        if site.kind is SiteKind.WWW and scope["type"] == "http":
            await self._redirect_to_apex(scope, site)(scope, receive, send)
            return
        scope.setdefault("state", {})["site"] = site
        await self.app(scope, receive, send)

    def _redirect_to_apex(self, scope: Scope, site: Site) -> Response:
        netloc = self.settings.base_domain
        if site.port is not None:
            netloc += f":{site.port}"
        url = f"{scope['scheme']}://{netloc}{scope.get('root_path', '')}{scope['path']}"
        if query := scope.get("query_string", b""):
            url += "?" + query.decode("latin-1")
        return RedirectResponse(url, status_code=301)


def get_site(request: Request) -> Site:
    """FastAPI dependency: the site set by `HostMiddleware`."""
    site: Site = request.state.site
    return site


def site_route(*kinds: SiteKind) -> type[APIRoute]:
    """A route class whose routes match only on the given kinds of site.

    Use it for a whole router: `APIRouter(route_class=site_route(SiteKind.ADMIN))`.
    On any other host the routes do not match at all, so the request falls through
    to the next route or to 404 (never 405).
    """
    allowed = frozenset(kinds)

    class SiteRoute(APIRoute):
        site_kinds = allowed

        def matches(self, scope: Scope) -> tuple[Match, Scope]:
            site = scope.get("state", {}).get("site")
            if site is None or site.kind not in self.site_kinds:
                return Match.NONE, {}
            return super().matches(scope)

    SiteRoute.__name__ = "SiteRoute_" + "_".join(sorted(allowed))
    return SiteRoute
