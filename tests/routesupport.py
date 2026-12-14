"""Every route the app answers on the admin host, and a check that one needs signing in.

`admin_routes(app)` walks every route of the app, through the routers it includes
(FastAPI's `iter_route_contexts`), and returns each method of each route that
can match on the admin host: the admin routers, and routers for every host. Each
comes with a URL to request, its path parameters filled in with sample values.
Anything it cannot classify (a mount other than `/static`, a plain Starlette
route) fails the test, so a new kind of route cannot slip past the check.
"""

import re
import uuid
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from starlette.convertors import FloatConvertor, IntegerConvertor, PathConvertor
from starlette.routing import Mount

from app.auth.public import is_public
from app.hosts import SiteKind
from app.templating import STATIC_PREFIX

ADMIN_ORIGIN = "https://admin.theold.town"
SAMPLE_UUID = uuid.UUID("00000000-0000-4000-8000-000000000001")


@dataclass(frozen=True)
class AdminRoute:
    method: str
    path_format: str  # as declared, without converters: "/media/{key}"
    url: str  # a path to request: "/media/sample/file.webp"
    public: bool  # marked PUBLIC (app/auth/public.py)


def _sample_url(path_format: str, param_convertors: dict[str, object]) -> str:
    values: dict[str, str] = {}
    for name, convertor in param_convertors.items():
        if isinstance(convertor, IntegerConvertor):
            values[name] = "1"
        elif isinstance(convertor, FloatConvertor):
            values[name] = "1.5"
        elif isinstance(convertor, PathConvertor):
            values[name] = "sample/file.webp"
        else:  # str or uuid: a UUID suits either
            values[name] = str(SAMPLE_UUID)
    return path_format.format(**values)


def admin_routes(app: FastAPI) -> list[AdminRoute]:
    """Each method of each route that answers on the admin host."""
    found: list[AdminRoute] = []
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if isinstance(route, Mount) and route.path == STATIC_PREFIX:
            continue  # static files: public on every host
        assert isinstance(route, APIRoute), f"cannot check {route!r}: not a FastAPI route"
        kinds = getattr(route, "site_kinds", None)  # from app.hosts.site_route
        if kinds is not None and SiteKind.ADMIN not in kinds:
            continue
        # The path and methods as served, after any include_router prefix.
        path_format: str = context.path_format or ""
        url = _sample_url(path_format, context.param_convertors)
        # Public as admin_guard sees it: from the route itself, as the guard does.
        public = is_public(route)
        for method in sorted(context.methods or ()):
            found.append(AdminRoute(method, path_format, url, public))
    return found


def anonymous_client(app: FastAPI) -> TestClient:
    """A client on the admin host with no session, holding an anonymous CSRF token
    (from the sign-in page) so its unsafe requests get past the CSRF check."""
    client = TestClient(app, base_url=ADMIN_ORIGIN, follow_redirects=False)
    page = client.get("/sign-in")
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found is not None, "no CSRF token on the sign-in page"
    client.headers["X-CSRF-Token"] = found.group(1)
    return client


def assert_requires_sign_in(client: TestClient, route: AdminRoute) -> None:
    """Fail unless an anonymous request to `route` is sent to the sign-in page."""
    response = client.request(route.method, route.url)
    location = response.headers.get("location", "")
    assert response.status_code == 303 and location.startswith("/sign-in"), (
        f"{route.method} {route.path_format} answered {response.status_code} "
        f"{location!r} without signing in; mark it PUBLIC only if it must be open"
    )
