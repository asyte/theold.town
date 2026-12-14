"""`AuthMiddleware`: the CSRF check and the cookie writer for the admin host.

On the admin host it checks every unsafe request (`app/auth/csrf.py`) before any
route sees it, answering a failure with 403, and writes the cookie changes queued
during the request (`app/auth/cookies.py`) when the response starts. On every
other host it does nothing at all, so no session or CSRF cookie is ever set there.

A URL-encoded form body is read here to find its `csrf_token` field, then handed on
to the route unchanged. Bodies over `MAX_FORM_BYTES` are refused with 413.
"""

import logging

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth import cookies, csrf
from app.config import Settings
from app.errors import error_page

logger = logging.getLogger("app.security")

MAX_FORM_BYTES = 1024 * 1024
"""The largest URL-encoded form the admin host accepts (long Markdown pages fit)."""

_FORM_TYPE = "application/x-www-form-urlencoded"


class _TooLarge(Exception):
    pass


async def _read_body(receive: Receive) -> list[Message]:
    """Every body message of the request, refusing more than `MAX_FORM_BYTES`."""
    messages: list[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            return messages
        size += len(message.get("body", b""))
        if size > MAX_FORM_BYTES:
            raise _TooLarge
        if not message.get("more_body", False):
            return messages


def _replay(messages: list[Message], receive: Receive) -> Receive:
    pending = list(messages)

    async def replay() -> Message:
        return pending.pop(0) if pending else await receive()

    return replay


class AuthMiddleware:
    """Runs after `HostMiddleware` (it needs the site) and `LocaleMiddleware` (the
    403 page is in the visitor's language)."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not csrf.is_admin(scope):
            await self.app(scope, receive, send)
            return

        if scope["method"] not in csrf.SAFE_METHODS:
            try:
                receive = await self._check(scope, receive)
            except _TooLarge:
                await PlainTextResponse("Request body too large", 413)(scope, receive, send)
                return
            except csrf.CsrfError as exc:
                logger.warning("CSRF check failed on %s: %s", scope["path"], exc)
                await self._refuse(scope)(scope, receive, self._sender(scope, send))
                return

        await self.app(scope, receive, self._sender(scope, send))

    async def _check(self, scope: Scope, receive: Receive) -> Receive:
        """Raise `CsrfError` if the request fails; return the `receive` to pass on."""
        csrf.check_origin(scope)
        headers = Headers(scope=scope)
        submitted = headers.get(csrf.HEADER)
        content_type = headers.get("content-type", "").split(";")[0].strip().lower()
        if submitted is None and content_type == _FORM_TYPE:
            messages = await _read_body(receive)
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.request")
            submitted = csrf.form_token(body)
            receive = _replay(messages, receive)
        csrf.check_token(scope, submitted, self.settings)
        return receive

    def _refuse(self, scope: Scope) -> Response:
        return error_page(Request(scope), 403)

    def _sender(self, scope: Scope, send: Send) -> Send:
        async def send_with_cookies(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in cookies.queued_cookies(scope).items():
                    headers.append(
                        "set-cookie", cookies.set_cookie_header(name, value, self.settings)
                    )
            await send(message)

        return send_with_cookies
