"""The language of each request, and the route that changes it.

`LocaleMiddleware` picks the language (`negotiation.select_language`) and stores on
`request.state`:

- `language`: the chosen `Language`;
- `languages`: the languages the visitor may switch between;
- `translations`: a `gettext.NullTranslations` for the chosen language.

Templates translate with these through the Jinja i18n extension
(`app/templating.py`); Python code calls `gettext(request)`. HTML responses get
`Vary: Accept-Language, Cookie`, since the same URL is served in several languages.

The language switcher posts to `/language`, which sets the `lang` cookie and sends
the visitor back to the page they were on. The cookie is essential (it only
remembers a choice the visitor made), so it needs no consent banner.
"""

from collections.abc import Callable
from gettext import NullTranslations
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth.public import PUBLIC
from app.hosts import SiteKind, site_route
from app.i18n.catalogs import SOURCE_LANGUAGE, Catalogs, Language
from app.i18n.negotiation import select_language

LANG_COOKIE = "lang"
LANG_COOKIE_MAX_AGE = 365 * 24 * 60 * 60
MAX_FORM_BYTES = 4096

_NULL_TRANSLATIONS = NullTranslations()


def allowed_languages(catalogs: Catalogs, scope: Scope) -> list[Language]:
    """The languages a request may be served in. Every complete language for now;
    M2.001 narrows this to the municipality's languages."""
    return catalogs.complete


class LocaleMiddleware:
    """Choose each request's language. Runs after `HostMiddleware`, so the site is
    known when M2.001 needs it."""

    def __init__(self, app: ASGIApp, catalogs: Catalogs) -> None:
        self.app = app
        self.catalogs = catalogs

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        allowed = allowed_languages(self.catalogs, scope)
        by_code = {language.code: language for language in allowed}
        default = by_code.get(SOURCE_LANGUAGE, allowed[0])
        code = select_language(
            _cookie(headers, LANG_COOKIE),
            headers.get("accept-language"),
            list(by_code),
            default.code,
        )
        state = scope.setdefault("state", {})
        state["language"] = by_code[code]
        state["languages"] = allowed
        state["translations"] = self.catalogs.translations(code)

        async def send_with_vary(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                if response_headers.get("content-type", "").startswith("text/html"):
                    response_headers.add_vary_header("Accept-Language")
                    response_headers.add_vary_header("Cookie")
            await send(message)

        await self.app(scope, receive, send_with_vary)


def _cookie(headers: Headers, name: str) -> str | None:
    """One cookie from the `Cookie` header, without Starlette's full cookie parsing."""
    for header in headers.getlist("cookie"):
        for pair in header.split(";"):
            key, _, value = pair.strip().partition("=")
            if key == name:
                return value.strip().strip('"')
    return None


def translations(request: Request) -> NullTranslations:
    """The request's translations; a no-op (English) if the middleware did not run."""
    found: NullTranslations = getattr(request.state, "translations", _NULL_TRANSLATIONS)
    return found


def gettext(request: Request) -> Callable[[str], str]:
    """The `gettext` function for the request's language: `_ = gettext(request)`."""
    return translations(request).gettext


def current_language(request: Request) -> str:
    """The request's language tag (`en` if the middleware did not run)."""
    language: Language | None = getattr(request.state, "language", None)
    return language.code if language else SOURCE_LANGUAGE


# --- Changing language ------------------------------------------------------------

router = APIRouter(
    route_class=site_route(SiteKind.APEX, SiteKind.ADMIN, SiteKind.MUNICIPALITY),
    include_in_schema=False,
    dependencies=[PUBLIC],  # the sign-in page has the switcher too
)


def safe_next(target: str | None) -> str:
    """`target` if it is a path on this site, otherwise `/`. Refuses other sites
    (`//example.com`, `/\\example.com`, `https://...`) so the form cannot be used as
    an open redirect."""
    if (
        not target
        or not target.startswith("/")
        or target.startswith(("//", "/\\"))
        or any(ord(c) < 0x20 or c == "\\" for c in target)
    ):
        return "/"
    return target


@router.post("/language")
async def change_language(request: Request) -> Response:
    """Set the `lang` cookie to the chosen language and go back to the page.

    The form is URL-encoded and small, so it is parsed here rather than with a
    multipart library. An unknown language changes nothing.
    """
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_FORM_BYTES:
            return Response(status_code=413)
        body.extend(chunk)
    fields = parse_qs(body.decode("utf-8", "replace"))
    chosen = fields.get("lang", [""])[0]
    response = RedirectResponse(safe_next(fields.get("next", [None])[0]), status_code=303)
    allowed = {language.code for language in getattr(request.state, "languages", [])}
    if chosen in allowed:
        response.set_cookie(
            LANG_COOKIE,
            chosen,
            max_age=LANG_COOKIE_MAX_AGE,
            path="/",
            secure=request.url.scheme == "https",
            httponly=True,
            samesite="lax",
        )
    return response
