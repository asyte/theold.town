"""Security headers on every response.

Everything the pages use (CSS, scripts, fonts, images) is served by the app itself,
so the Content Security Policy allows only the page's own origin: no third-party
origins, no inline scripts or styles, no plugins, and no framing. A page that needs
an inline script later should get a per-request nonce rather than `'unsafe-inline'`.

`Permissions-Policy` turns off powerful browser features. A route that needs one
(geolocation for nearby photos, the camera for the AR overlay) sets its own
`Permissions-Policy` header, and this middleware leaves a header the route already
set alone.

HSTS is sent only over HTTPS, which in production means behind nginx
(`X-Forwarded-Proto: https`, see `app/proxy.py`). Development runs on plain HTTP and
never gets it, so `*.localhost` is not pinned to HTTPS in the browser.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

PERMISSIONS_POLICY = ", ".join(
    f"{feature}=()"
    for feature in (
        "accelerometer",
        "autoplay",
        "camera",
        "display-capture",
        "geolocation",
        "gyroscope",
        "magnetometer",
        "microphone",
        "midi",
        "payment",
        "usb",
    )
)

HSTS = "max-age=63072000; includeSubDomains"

BASE_HEADERS: tuple[tuple[str, str], ...] = (
    ("Content-Security-Policy", CONTENT_SECURITY_POLICY),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("X-Content-Type-Options", "nosniff"),
    ("Permissions-Policy", PERMISSIONS_POLICY),
    ("Cross-Origin-Opener-Policy", "same-origin"),
)


def security_headers(scheme: str) -> list[tuple[str, str]]:
    """The headers for a response sent over `scheme` (`http` or `https`)."""
    headers = list(BASE_HEADERS)
    if scheme == "https":
        headers.append(("Strict-Transport-Security", HSTS))
    return headers


def add_security_headers(headers: MutableHeaders, scheme: str) -> None:
    """Add each security header that `headers` does not already have."""
    for name, value in security_headers(scheme):
        if name not in headers:
            headers[name] = value


class SecurityHeadersMiddleware:
    """Add the security headers to every HTTP response.

    Responses made by Starlette's outermost error handler (the 500 page) do not pass
    through here; `app/errors.py` adds the same headers to those itself.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                # Read the scheme now: the proxy middleware may have set it.
                add_security_headers(MutableHeaders(scope=message), scope["scheme"])
            await send(message)

        await self.app(scope, receive, send_with_headers)
