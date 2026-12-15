"""Fixtures for the unit tests, which have no database."""

from collections.abc import Iterator

import pytest

from app.public import routes as public_routes


@pytest.fixture(autouse=True)
def no_subdomain_redirects(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Municipality hosts look up renamed subdomains in the database on every request
    (`follow_renamed_subdomain`); here none is renamed. The integration tests use the
    real lookup (tests/integration/test_municipalities.py)."""

    async def none(*_args: object) -> None:
        return None

    monkeypatch.setattr(public_routes, "redirect_target", none)
    yield
