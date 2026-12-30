"""Fixtures for the unit tests, which have no database."""

import uuid
from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest
from i18nsupport import PSEUDO
from sqlalchemy.ext.asyncio import AsyncSession

from app import hosts
from app.hosts import HostedMunicipality, HostLookup
from app.models.municipality import Municipality, MunicipalityStatus
from app.public import routes
from app.public.dates import DateOptions


def published(subdomain: str) -> HostLookup:
    """A published municipality at `subdomain`, named after it."""
    return HostLookup(
        HostedMunicipality(
            id=uuid.uuid5(uuid.NAMESPACE_DNS, subdomain),
            name=subdomain,
            subdomain=subdomain,
            status=MunicipalityStatus.PUBLISHED,
            languages=("en", PSEUDO),
            default_language="en",
            storage_key=subdomain,
        )
    )


@pytest.fixture(autouse=True)
def every_subdomain_is_published(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Municipality hosts look up their subdomain in the database
    (`app.hosts.look_up_host`); here every subdomain is a published municipality
    named after it. tests/unit/test_municipality_hosts.py sets its own; the
    integration tests use the real lookup (tests/integration/test_municipality_hosts.py)."""

    async def lookup(_db: AsyncSession, subdomain: str) -> HostLookup:
        return published(subdomain)

    async def details(_db: AsyncSession, town: HostedMunicipality) -> tuple[Municipality, None]:
        return Municipality(id=town.id, description="", state_or_region=""), None

    monkeypatch.setattr(routes, "home_details", details)
    monkeypatch.setattr(routes, "published_photos", AsyncMock(return_value=([], 1)))
    monkeypatch.setattr(routes, "date_options", AsyncMock(return_value=DateOptions([1920], 1)))
    monkeypatch.setattr(hosts, "look_up_host", lookup)
    yield
