"""Error pages: 403, 404, 410 and 500, in the layout of the site the request was for.

The admin host gets `admin/error.html`; every other host (the homepage, the
municipality sites, unknown hosts) gets `public/error.html`. Other HTTP errors
(400, 405, 422 and so on) keep FastAPI's default answers. An archived municipality's
site (`SiteGoneError`, app/hosts.py) gets the 410 page with its own text.

An uncaught exception is logged and answered with the 500 page by
`app.logs.RequestLogMiddleware`, which calls `server_error_response`. The page shows
the request's ID (also in the `X-Request-ID` header) so a visitor can quote it, and
never the exception or a traceback.
"""

from typing import cast

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException
from starlette.responses import PlainTextResponse, Response

from app.hosts import SiteGoneError, SiteKind
from app.i18n import N_, gettext
from app.security_headers import add_security_headers
from app.templating import templates

# Status code: (page title, explanation), in English; translated per request.
ERROR_TEXTS: dict[int, tuple[str, str]] = {
    # The admin host's CSRF check (app/auth/csrf.py): an old form, or another site.
    403: (
        N_("Request refused"),
        N_(
            "The form was out of date or was sent from another site. Go back, reload "
            "the page and try again."
        ),
    ),
    404: (
        N_("Page not found"),
        N_("There is no page at this address. Check that the address is typed correctly."),
    ),
    410: (
        N_("Page removed"),
        N_("This page has been removed and is no longer available."),
    ),
    500: (
        N_("Something went wrong"),
        N_("The server could not complete your request. Please try again in a few minutes."),
    ),
}

SITE_GONE_TEXTS = (
    N_("Site no longer available"),
    N_("This municipality's site has been taken down and is no longer available."),
)


def error_page(
    request: Request,
    status_code: int,
    request_id: str | None = None,
    texts: tuple[str, str] | None = None,
) -> Response:
    """The error page for `status_code` (403, 404, 410 or 500) in the request's layout,
    showing `request_id` if given. `texts` replaces the usual title and message."""
    site = getattr(request.state, "site", None)
    layout = "admin" if site is not None and site.kind is SiteKind.ADMIN else "public"
    _ = gettext(request)
    title, message = (_(text) for text in texts or ERROR_TEXTS[status_code])
    return templates.TemplateResponse(
        request,
        f"{layout}/error.html",
        {
            "status_code": status_code,
            "title": title,
            "message": message,
            "request_id": request_id,
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


async def handle_http_exception(request: Request, exc: Exception) -> Response:
    exc = cast(HTTPException, exc)  # registered for HTTPException only
    if isinstance(exc, SiteGoneError):
        return error_page(request, 410, texts=SITE_GONE_TEXTS)
    if exc.status_code in (404, 410):
        return error_page(request, exc.status_code)
    return await http_exception_handler(request, exc)


def server_error_response(request: Request) -> Response:
    """The 500 page, with the request ID. It is sent from outside the security
    headers middleware, so the headers are added here."""
    request_id = getattr(request.state, "request_id", None)
    try:
        response = error_page(request, 500, request_id)
    except Exception:  # the error page itself failed: answer in plain text
        text = "Internal Server Error"
        if request_id:
            text += f"\nReference: {request_id}"
        response = PlainTextResponse(text, status_code=500)
    add_security_headers(response.headers, request.url.scheme)
    return response


async def handle_server_error(request: Request, exc: Exception) -> Response:
    """Starlette's last resort, for an exception raised outside
    `RequestLogMiddleware` (in the proxy headers middleware)."""
    return server_error_response(request)


def install(app: FastAPI) -> None:
    """Register the error pages on `app`."""
    app.add_exception_handler(HTTPException, handle_http_exception)
    app.add_exception_handler(Exception, handle_server_error)
