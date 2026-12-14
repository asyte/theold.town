"""Protection against cross-site request forgery on the admin host.

Every request on the admin host with an unsafe method (anything but GET, HEAD,
OPTIONS and TRACE) is checked by `AuthMiddleware` before it reaches a route:

1. `Sec-Fetch-Site`, if the browser sent it, must be `same-origin` (or `none`, a
   request the user started themselves). A form posted from another site, a
   municipality site included, is refused.
2. `Origin`, if sent, must be the admin host's own origin. `Origin: null` is refused.
3. The request must carry the synchronizer token: the `csrf_token` field of a
   URL-encoded form, or the `X-CSRF-Token` header (for requests made by scripts, and
   for multipart uploads, whose bodies are not read here).

A failure is answered with 403 and the route never runs.

The token is tied to the session: it is an HMAC, keyed with `SECRET_KEY`, of the
browser's session cookie. Another site cannot read that cookie, so it cannot work
out the token; and since the session ID changes at sign-in, so does the token.
Before sign-in (the sign-in form, the language switcher) there is no session, so
the token is tied in the same way to a random `csrf` cookie instead, set the first
time a page needs a token.

Templates put the token in a form with `{{ csrf_field() }}`, which every form on
the admin host must include. On the public sites it renders nothing: they have no
session and set no cookie, and their only form, the language switcher, changes
nothing but the visitor's own language.
"""

import base64
import hashlib
import hmac
import secrets
from urllib.parse import parse_qs, urlsplit

from markupsafe import Markup
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import Scope

from app.auth import cookies
from app.config import Settings
from app.hosts import SiteKind

FIELD = "csrf_token"
HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


class CsrfError(Exception):
    """The request failed the CSRF check. The message says why, for the log."""


def is_admin(scope: Scope) -> bool:
    site = scope.get("state", {}).get("site")
    return site is not None and site.kind is SiteKind.ADMIN


def token_for(binding: str, settings: Settings) -> str:
    """The CSRF token for a session cookie (or anonymous CSRF cookie) value."""
    key = settings.secret_key.get_secret_value().encode()
    digest = hmac.new(key, b"csrf\x00" + binding.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _binding(scope: Scope, settings: Settings) -> str | None:
    """The cookie the token is tied to: the session cookie, else the CSRF cookie.

    Each is the value the browser will hold after this response: one set or deleted
    during this request (at sign-in, or a stale session cookie being cleared) counts
    instead of the one the request carried.
    """
    queued = cookies.queued_cookies(scope)
    headers = Headers(scope=scope)
    for base in (cookies.SESSION, cookies.CSRF):
        name = cookies.cookie_name(base, settings)
        value = queued[name] if name in queued else cookies.read_cookie(headers, name)
        if value:
            return value
    return None


def csrf_token(request: Request) -> str:
    """The token for forms in this response; empty on any host but the admin host.

    Sets the anonymous `csrf` cookie if the visitor has neither it nor a session.
    """
    if not is_admin(request.scope):
        return ""
    settings: Settings = request.app.state.settings
    binding = _binding(request.scope, settings)
    if binding is None:
        binding = secrets.token_urlsafe(32)
        cookies.queue_cookie(request.scope, cookies.cookie_name(cookies.CSRF, settings), binding)
    return token_for(binding, settings)


def csrf_field(request: Request) -> Markup:
    """The hidden form field carrying the token (`{{ csrf_field() }}` in templates)."""
    token = csrf_token(request)
    if not token:
        return Markup("")
    return Markup('<input type="hidden" name="{}" value="{}">').format(FIELD, token)


def _origin(scheme: str, host: str) -> str:
    """`scheme://host[:port]`, lowercase, without the scheme's default port."""
    host = host.lower()
    default = _DEFAULT_PORTS.get(scheme)
    if default is not None and host.endswith(f":{default}"):
        host = host.removesuffix(f":{default}")
    return f"{scheme}://{host}"


def check_origin(scope: Scope) -> None:
    """Raise `CsrfError` unless the request came from the admin host itself."""
    headers = Headers(scope=scope)
    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site.lower() not in _ALLOWED_FETCH_SITES:
        raise CsrfError(f"Sec-Fetch-Site is {fetch_site!r}")
    origin = headers.get("origin")
    if origin is None:
        return
    parts = urlsplit(origin.strip())
    expected = _origin(scope["scheme"], headers.get("host", ""))
    if not parts.scheme or not parts.netloc or _origin(parts.scheme, parts.netloc) != expected:
        raise CsrfError("Origin is another site")


def form_token(body: bytes) -> str | None:
    """The `csrf_token` field of a URL-encoded form body."""
    values = parse_qs(body.decode("utf-8", "replace")).get(FIELD)
    return values[0] if values else None


def check_token(scope: Scope, submitted: str | None, settings: Settings) -> None:
    """Raise `CsrfError` unless `submitted` is the token for this request's cookies."""
    if not submitted:
        raise CsrfError("no token")
    binding = _binding(scope, settings)
    if binding is None:
        raise CsrfError("no session or CSRF cookie")
    if not hmac.compare_digest(submitted.encode(), token_for(binding, settings).encode()):
        raise CsrfError("wrong token")
