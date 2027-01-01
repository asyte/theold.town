"""Application factory: logging, routers for each kind of site, static files, error
pages, and the middleware that logs each request (`app/logs.py`), picks the site
from the `Host` header (`app/hosts.py`), adds security headers
(`app/security_headers.py`) and guards the admin host (`app/auth/`): CSRF checks
and cookies in `AuthMiddleware`, and sign-in required on every route not marked
public (`admin_guard`, `app/auth/authorization.py`).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from app import errors, health
from app.admin import account as admin_account
from app.admin import activity as admin_activity
from app.admin import map_settings as admin_map_settings
from app.admin import municipalities as admin_municipalities
from app.admin import photo_edit, photo_placement, photo_publication, photo_versions
from app.admin import photos as admin_photos
from app.admin import places as admin_places
from app.admin import routes as admin_routes
from app.admin import shell as admin_shell
from app.auth import routes as auth_routes
from app.auth.authorization import admin_guard
from app.auth.middleware import AuthMiddleware
from app.config import Settings, get_settings
from app.db import dispose_engines
from app.hosts import HostMiddleware, MunicipalityHostCache
from app.i18n import Catalogs
from app.i18n import web as i18n_web
from app.logs import RequestLogMiddleware, configure_logging
from app.proxy import ProxyHeadersMiddleware
from app.public import routes as public_routes
from app.public.search import SearchLimiter
from app.public.source import checkout_source_url
from app.security_headers import SecurityHeadersMiddleware
from app.storage import close_storages
from app.storage import web as storage_web
from app.templating import STATIC_DIR, STATIC_PREFIX, StaticAssets


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await dispose_engines()
        await close_storages()


def create_app(settings: Settings | None = None, catalogs: Catalogs | None = None) -> FastAPI:
    """Build and return the FastAPI application.

    Settings are read and validated here, so a bad configuration stops the app at
    startup with a message naming the variables. Routes get settings through the
    `get_settings` dependency; tests pass their own `settings` or override it.
    The database is reached on first use (`app.db.get_session`), not at startup.
    Translation catalogs are read here too (`app/i18n/`); tests may pass their own.
    """
    # No /docs, /redoc or /openapi.json: they load scripts from a third-party CDN,
    # which the Content Security Policy forbids, and would answer on every host.
    # Every route of every router included below gets `admin_guard`: on the admin
    # host, nothing but the routes marked PUBLIC answers without signing in. Then
    # `load_shell` gives admin pages the municipality switcher (app/admin/shell.py).
    app = FastAPI(
        title="The Old Town",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[
            Depends(admin_guard),
            Depends(admin_shell.load_shell),
            # Clear messages after rendering, before the browser can request another page.
            Depends(admin_shell.show_flashes, scope="function"),
        ],
    )
    if settings is None:
        settings = get_settings()
    else:
        app.dependency_overrides[get_settings] = lambda: settings
    configure_logging(settings)
    app.state.settings = settings
    app.state.source_code_url = str(settings.source_code_url or checkout_source_url())
    if catalogs is None:
        catalogs = Catalogs()
    app.state.catalogs = catalogs
    app.state.municipality_hosts = MunicipalityHostCache()
    app.state.search_limiter = SearchLimiter(settings.search_requests_per_minute)

    app.include_router(health.router)
    app.include_router(i18n_web.router)
    app.include_router(admin_routes.router)
    app.include_router(admin_account.router)
    app.include_router(admin_activity.router)
    app.include_router(admin_municipalities.router)
    app.include_router(admin_photos.router)
    app.include_router(photo_edit.router)
    app.include_router(photo_placement.router)
    app.include_router(photo_publication.router)
    app.include_router(photo_versions.router)
    app.include_router(admin_map_settings.router)
    app.include_router(admin_places.router)
    app.include_router(admin_shell.router)
    app.include_router(auth_routes.router)
    app.include_router(public_routes.homepage_router)
    app.include_router(public_routes.municipality_router)
    app.include_router(storage_web.public_router)
    app.include_router(storage_web.private_router)
    app.mount(STATIC_PREFIX, StaticAssets(directory=STATIC_DIR), name="static")
    errors.install(app)
    auth_routes.install(app)

    # The last added runs first: proxy headers, then the request log (request ID,
    # access line, 500 page; it sees the visitor's address and host), then security
    # headers (so they are on every response, the 400 for a bad Host included), then
    # the site, then the initial language, then the admin CSRF check and session cookies.
    geometry_bytes = admin_municipalities.MAX_ENCODED_OUTLINE_BYTES
    app.add_middleware(
        AuthMiddleware,
        settings=settings,
        large_fields={
            admin_municipalities.NEW_PATH: (b"outline", geometry_bytes),
            admin_map_settings.MAP_PATH: (b"tile_areas", geometry_bytes),
            photo_edit.router.prefix + "/edit": (b"text", photo_edit.TEXT_ENCODING_OVERHEAD),
            photo_edit.router.prefix + "/preview": (b"text", photo_edit.TEXT_ENCODING_OVERHEAD),
        },
    )
    app.add_middleware(i18n_web.LocaleMiddleware, catalogs=catalogs)
    app.add_middleware(HostMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestLogMiddleware)
    app.add_middleware(ProxyHeadersMiddleware, trusted=settings.forwarded_networks)
    return app
