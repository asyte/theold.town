"""Application factory.

Later tasks add settings (M1.003), host-based routing (M1.006), templates
(M1.007) and middleware here.
"""

from fastapi import FastAPI


def create_app() -> FastAPI:
    """Build and return the FastAPI application."""
    return FastAPI(title="The Old Town")
