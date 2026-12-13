"""Application factory.

Later tasks add host-based routing (M1.006), templates (M1.007) and middleware here.
"""

from fastapi import FastAPI

from app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and return the FastAPI application.

    Settings are read and validated here, so a bad configuration stops the app at
    startup with a message naming the variables. Routes get settings through the
    `get_settings` dependency; tests pass their own `settings` or override it.
    """
    app = FastAPI(title="The Old Town")
    if settings is None:
        settings = get_settings()
    else:
        app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    return app
