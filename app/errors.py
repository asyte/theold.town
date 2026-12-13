"""Error pages: 404, 410 and 500, in the layout of the site the request was for.

The admin host gets `admin/error.html`; every other host (the homepage, the
municipality sites, unknown hosts) gets `public/error.html`. Other HTTP errors
(400, 405, 422 and so on) keep FastAPI's default answers.

M1.010 adds logging and a request ID to the 500 page.
"""

from typing import cast

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException
from starlette.responses import PlainTextResponse, Response

from app.hosts import SiteKind
from app.i18n import N_, gettext
from app.security_headers import add_security_headers
from app.templating import templates

# Status code: (page title, explanation), in English; translated per request.
ERROR_TEXTS: dict[int, tuple[str, str]] = {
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


def error_page(request: Request, status_code: int) -> Response:
    """The error page for `status_code` (404, 410 or 500) in the request's layout."""
    site = getattr(request.state, "site", None)
    layout = "admin" if site is not None and site.kind is SiteKind.ADMIN else "public"
    _ = gettext(request)
    title, message = (_(text) for text in ERROR_TEXTS[status_code])
    return templates.TemplateResponse(
        request,
        f"{layout}/error.html",
        {"status_code": status_code, "title": title, "message": message},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


async def handle_http_exception(request: Request, exc: Exception) -> Response:
    exc = cast(HTTPException, exc)  # registered for HTTPException only
    if exc.status_code in (404, 410):
        return error_page(request, exc.status_code)
    return await http_exception_handler(request, exc)


async def handle_server_error(request: Request, exc: Exception) -> Response:
    """The 500 page. Starlette calls this from its outermost middleware, outside the
    security headers middleware, so the headers are added here."""
    try:
        response = error_page(request, 500)
    except Exception:  # the error page itself failed: answer in plain text
        response = PlainTextResponse("Internal Server Error", status_code=500)
    add_security_headers(response.headers, request.url.scheme)
    return response


def install(app: FastAPI) -> None:
    """Register the error pages on `app`."""
    app.add_exception_handler(HTTPException, handle_http_exception)
    app.add_exception_handler(Exception, handle_server_error)
