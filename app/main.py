"""Application factory: routers for each kind of site, static files, error pages,
and the middleware that picks the site from the `Host` header (`app/hosts.py`) and
adds security headers (`app/security_headers.py`).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import errors, health
from app.admin import routes as admin_routes
from app.config import Settings, get_settings
from app.db import dispose_engines
from app.hosts import HostMiddleware
from app.proxy import ProxyHeadersMiddleware
from app.public import routes as public_routes
from app.security_headers import SecurityHeadersMiddleware
from app.templating import STATIC_DIR, STATIC_PREFIX, StaticAssets


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    await dispose_engines()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and return the FastAPI application.

    Settings are read and validated here, so a bad configuration stops the app at
    startup with a message naming the variables. Routes get settings through the
    `get_settings` dependency; tests pass their own `settings` or override it.
    The database is reached on first use (`app.db.get_session`), not at startup.
    """
    # No /docs, /redoc or /openapi.json: they load scripts from a third-party CDN,
    # which the Content Security Policy forbids, and would answer on every host.
    app = FastAPI(
        title="The Old Town", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    if settings is None:
        settings = get_settings()
    else:
        app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings

    app.include_router(health.router)
    app.include_router(admin_routes.router)
    app.include_router(public_routes.homepage_router)
    app.include_router(public_routes.municipality_router)
    app.mount(STATIC_PREFIX, StaticAssets(directory=STATIC_DIR), name="static")
    errors.install(app)

    # The last added runs first: proxy headers, then security headers (so they are
    # on every response, the 400 for a bad Host included), then the site.
    app.add_middleware(HostMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(ProxyHeadersMiddleware, trusted=settings.forwarded_networks)
    return app
