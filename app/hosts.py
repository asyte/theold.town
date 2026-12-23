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

## Municipality sites

Wildcard DNS sends every subdomain to the app, so on a municipality host the
subdomain is then looked up (`resolve_municipality`, a dependency of the public
municipality router):

| The subdomain is...                                  | Answer                          |
| ---------------------------------------------------- | ------------------------------- |
| a published municipality's                           | the page (`state.municipality`) |
| a draft's, with a valid `?preview=` token            | the page, labelled a preview    |
| a draft's, without one (or with an expired one)      | 404, as if it did not exist     |
| an archived municipality's                           | 410, "no longer available"      |
| an old subdomain of a renamed one, still redirecting | 301 to the current subdomain    |
| anything else                                        | 404                             |

Lookups are cached in the app's process (`MunicipalityHostCache`, on `app.state`)
for `HOST_CACHE_SECONDS`, unknown subdomains included, so a stream of made-up
subdomains costs one query each at most. The cache is replaced whenever a
municipality changes (`forget_municipality_hosts`, called after the commit by the
admin pages). With several worker processes only the one that made the change is
cleared at once; the others catch up within `HOST_CACHE_SECONDS`.

A preview token (`preview_token`) is an HMAC, keyed with `SECRET_KEY`, of the
municipality's ID and an expiry time, `PREVIEW_MINUTES` ahead. The admin panel makes
one when a signed-in user follows "Preview" (`app/admin/municipalities.py`): the
session cookie is the admin host's only, so the municipality's host cannot see it,
and the token in the URL proves the link came from the admin panel. It works only
for that municipality and only until it expires. Pages answered in preview are not
stored or indexed (`preview_headers`).
"""

import base64
import hashlib
import hmac
import ipaddress
import re
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings, get_settings
from app.db import get_session, utc_now
from app.models.municipality import Municipality, MunicipalityStatus, find_redirect

_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_MAX_HOST_LENGTH = 253

HOST_CACHE_SECONDS = 30.0
"""How long a subdomain's lookup is kept before the database is asked again."""
HOST_CACHE_SIZE = 2048
"""The most subdomains kept; the least recently used goes first."""
PREVIEW_PARAM = "preview"
"""The query parameter that carries a preview token."""
PREVIEW_MINUTES = 60
"""How long a preview link works after it is made."""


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
        if not re.fullmatch(r"[0-9]{1,5}", port_text):
            raise MalformedHostError("not a valid port")
        port = int(port_text)
        if not 0 < port < 65536:
            raise MalformedHostError("not a valid port")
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
        # Only raw_path distinguishes an escaped slash from a path separator.
        if raw_path := scope.get("raw_path"):
            path = quote(raw_path, safe="/%:@!$&'()*+,;=")
        else:
            path = quote(scope["path"])
        root = scope.get("root_path", "").rstrip("/")
        if root and scope["path"] != root and not scope["path"].startswith(root + "/"):
            path = quote(root) + path
        url = f"{scope['scheme']}://{netloc}{path}"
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


# Municipality sites


@dataclass(frozen=True)
class HostedMunicipality:
    """What a request on a municipality host knows of its municipality
    (`request.state.municipality`): a copy, safe to keep in the cache. Load the
    `Municipality` row by `id` for anything else."""

    id: uuid.UUID
    name: str
    subdomain: str
    status: MunicipalityStatus
    languages: tuple[str, ...]
    default_language: str
    storage_key: str


@dataclass(frozen=True)
class HostLookup:
    """What a subdomain was found to be: a municipality's, an old one redirecting
    (until `redirect_until`), or neither."""

    municipality: HostedMunicipality | None = None
    redirect_to: str | None = None
    redirect_until: datetime | None = None


async def look_up_host(db: AsyncSession, subdomain: str) -> HostLookup:
    """Ask the database what `subdomain` is."""
    row = (
        await db.execute(
            select(
                Municipality.id,
                Municipality.name,
                Municipality.subdomain,
                Municipality.status,
                Municipality.languages,
                Municipality.default_language,
                Municipality.storage_key,
            ).where(Municipality.subdomain == subdomain)
        )
    ).one_or_none()
    if row is not None:
        return HostLookup(
            HostedMunicipality(
                id=row.id,
                name=row.name,
                subdomain=row.subdomain,
                status=row.status,
                languages=tuple(row.languages),
                default_language=row.default_language,
                storage_key=row.storage_key,
            )
        )
    redirect = await find_redirect(db, subdomain)
    if redirect is not None:
        return HostLookup(redirect_to=redirect.target, redirect_until=redirect.expires_at)
    return HostLookup()


class MunicipalityHostCache:
    """Subdomain lookups, each kept for `ttl` seconds, at most `size` of them."""

    def __init__(
        self,
        ttl: float = HOST_CACHE_SECONDS,
        size: int = HOST_CACHE_SIZE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl = ttl
        self.size = size
        self.clock = clock
        self._entries: OrderedDict[str, tuple[float, HostLookup]] = OrderedDict()

    def get(self, subdomain: str) -> HostLookup | None:
        entry = self._entries.get(subdomain)
        if entry is None:
            return None
        stored_at, lookup = entry
        if self.clock() - stored_at >= self.ttl:
            del self._entries[subdomain]
            return None
        self._entries.move_to_end(subdomain)
        return lookup

    def put(self, subdomain: str, lookup: HostLookup) -> None:
        self._entries[subdomain] = (self.clock(), lookup)
        self._entries.move_to_end(subdomain)
        while len(self._entries) > self.size:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


def host_cache(request: Request) -> MunicipalityHostCache:
    """The app's cache of subdomain lookups (made on first use)."""
    state = request.app.state
    cache: MunicipalityHostCache | None = getattr(state, "municipality_hosts", None)
    if cache is None:
        cache = state.municipality_hosts = MunicipalityHostCache()
    return cache


def forget_municipality_hosts(request: Request) -> None:
    """Call after committing any change to a municipality (its status, subdomain or
    anything a public page shows), so its site answers accordingly at once."""
    # In-flight lookups can still write to the old cache after a save.
    request.app.state.municipality_hosts = MunicipalityHostCache()


def _preview_signature(municipality_id: uuid.UUID, expires: int, settings: Settings) -> str:
    key = settings.secret_key.get_secret_value().encode()
    message = b"preview\x00" + str(municipality_id).encode() + b"\x00" + str(expires).encode()
    digest = hmac.new(key, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def preview_token(municipality_id: uuid.UUID, settings: Settings, now: float | None = None) -> str:
    """A token that shows the municipality's site in preview for `PREVIEW_MINUTES`."""
    expires = int((time.time() if now is None else now) + PREVIEW_MINUTES * 60)
    return f"{expires}.{_preview_signature(municipality_id, expires, settings)}"


def check_preview_token(
    token: str, municipality_id: uuid.UUID, settings: Settings, now: float | None = None
) -> bool:
    """Whether `token` is a preview token for the municipality, not yet expired."""
    expires_text, dot, signature = token.partition(".")
    if not dot or not re.fullmatch(r"[0-9]{1,19}", expires_text):
        return False
    expires = int(expires_text)
    if expires <= (time.time() if now is None else now):
        return False
    expected = _preview_signature(municipality_id, expires, settings)
    return hmac.compare_digest(signature.encode(), expected.encode())


class SiteGoneError(HTTPException):
    """410 for an archived municipality's site: its own "no longer available" page
    (`app/errors.py`)."""

    def __init__(self) -> None:
        super().__init__(status_code=410)


async def resolve_municipality(
    request: Request,
    site: Annotated[Site, Depends(get_site)],
    db: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> HostedMunicipality:
    """FastAPI dependency for the municipality sites' routes: the municipality the
    host is for, also set on `request.state.municipality`, with
    `request.state.preview` saying whether it is shown in preview. Raises the 301,
    404 or 410 described at the top of this module."""
    subdomain = site.subdomain
    if subdomain is None:
        raise HTTPException(status_code=404)
    cache = host_cache(request)
    lookup = cache.get(subdomain)
    if lookup is None:
        lookup = await look_up_host(db, subdomain)
        cache.put(subdomain, lookup)

    municipality = lookup.municipality
    if municipality is None:
        if (
            lookup.redirect_to is not None
            and lookup.redirect_until is not None
            and lookup.redirect_until > utc_now()
        ):
            url = request.url.replace(hostname=f"{lookup.redirect_to}.{settings.base_domain}")
            raise HTTPException(status_code=301, headers={"Location": str(url)})
        raise HTTPException(status_code=404)
    if municipality.status is MunicipalityStatus.ARCHIVED:
        raise SiteGoneError()
    preview = False
    if municipality.status is MunicipalityStatus.DRAFT:
        token = request.query_params.get(PREVIEW_PARAM, "")
        if not check_preview_token(token, municipality.id, settings):
            raise HTTPException(status_code=404)
        preview = True
    request.state.municipality = municipality
    request.state.preview = preview
    return municipality


def preview_headers(request: Request) -> dict[str, str]:
    """Headers for a municipality page: in preview, not to be stored or indexed."""
    if getattr(request.state, "preview", False):
        return {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
    return {}
