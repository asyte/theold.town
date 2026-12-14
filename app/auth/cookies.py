"""The admin host's cookies: the session cookie and the anonymous CSRF cookie.

Both are set only on the admin host, never on the public sites. In production they
have the full form:

    __Host-session=...; Path=/; Secure; HttpOnly; SameSite=Lax

The `__Host-` prefix makes the browser refuse the cookie unless it is `Secure`,
has `Path=/` and no `Domain`, so it is sent to the admin host alone and no other
subdomain can set or overwrite it. Development runs on plain HTTP (M1.004), where a
`Secure` cookie may not be kept, so when `BASE_DOMAIN=localhost`, and only then,
the cookies drop the prefix and `Secure`. Every other domain gets the full form,
whatever the request's scheme or proxy headers say.

Code never sets these cookies on a response itself: it records the change with
`queue_cookie` and `AuthMiddleware` writes it when the response starts, on the
admin host only. That way a dependency can change a cookie whatever response the
route returns.
"""

from http.cookies import SimpleCookie

from starlette.datastructures import Headers
from starlette.types import Scope

from app.config import Settings

SESSION = "session"
CSRF = "csrf"

_PENDING = "auth_cookies"


def cookie_name(base: str, settings: Settings) -> str:
    """`__Host-<base>`, or plain `<base>` when `BASE_DOMAIN=localhost`."""
    return base if settings.is_local_development else f"__Host-{base}"


def set_cookie_header(name: str, value: str | None, settings: Settings) -> str:
    """The `Set-Cookie` value that sets cookie `name`, or deletes it if `value` is None.

    No `Max-Age`: the cookie lasts until the browser is closed, and the server ends
    the session sooner when it is idle or too old.
    """
    cookie: SimpleCookie = SimpleCookie()
    cookie[name] = value or ""
    morsel = cookie[name]
    morsel["path"] = "/"
    morsel["httponly"] = True
    morsel["samesite"] = "Lax"
    if not settings.is_local_development:
        morsel["secure"] = True
    if value is None:
        morsel["max-age"] = 0
        morsel["expires"] = "Thu, 01 Jan 1970 00:00:00 GMT"
    return morsel.OutputString()


def read_cookie(headers: Headers, name: str) -> str | None:
    """One cookie from the request's `Cookie` headers, or None if absent or empty."""
    for header in headers.getlist("cookie"):
        for pair in header.split(";"):
            key, _, value = pair.strip().partition("=")
            if key == name:
                return value.strip().strip('"') or None
    return None


def queue_cookie(scope: Scope, name: str, value: str | None) -> None:
    """Set (or with None delete) cookie `name` on this request's response. A later
    call for the same cookie replaces an earlier one."""
    scope.setdefault("state", {}).setdefault(_PENDING, {})[name] = value


def queued_cookies(scope: Scope) -> dict[str, str | None]:
    """The cookie changes queued for this request's response."""
    pending: dict[str, str | None] = scope.get("state", {}).get(_PENDING, {})
    return pending
