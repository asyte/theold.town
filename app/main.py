"""Application factory: routers for each kind of site, and the middleware that picks
the site from the `Host` header (`app/hosts.py`).

Later tasks add templates (M1.007) and more middleware here.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import health
from app.admin import routes as admin_routes
from app.config import Settings, get_settings
from app.db import dispose_engines
from app.hosts import HostMiddleware
from app.proxy import ProxyHeadersMiddleware
from app.public import routes as public_routes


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
    app = FastAPI(title="The Old Town", lifespan=lifespan)
    if settings is None:
        settings = get_settings()
    else:
        app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings

    app.include_router(health.router)
    app.include_router(admin_routes.router)
    app.include_router(public_routes.homepage_router)
    app.include_router(public_routes.municipality_router)

    # The last added runs first: proxy headers, then the site from the Host header.
    app.add_middleware(HostMiddleware, settings=settings)
    app.add_middleware(ProxyHeadersMiddleware, trusted=settings.forwarded_networks)
    return app
