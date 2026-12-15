"""Fixtures for the unit tests, which have no database."""

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app import hosts
from app.hosts import HostedMunicipality, HostLookup
from app.models.municipality import MunicipalityStatus


def published(subdomain: str) -> HostLookup:
    """A published municipality at `subdomain`, named after it."""
    return HostLookup(
        HostedMunicipality(
            id=uuid.uuid5(uuid.NAMESPACE_DNS, subdomain),
            name=subdomain,
            subdomain=subdomain,
            status=MunicipalityStatus.PUBLISHED,
            languages=("en",),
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

    monkeypatch.setattr(hosts, "look_up_host", lookup)
    yield
