"""The Municipality model without a database: subdomain, country and language rules,
and the storage key that never changes."""

import re

import pytest

import app.models  # noqa: F401  (every table, for the foreign keys)
from app.db import Base
from app.models.municipality import (
    RESERVED_SUBDOMAINS,
    InvalidMunicipalityError,
    Municipality,
    MunicipalityPlan,
    check_country,
    check_languages,
    check_subdomain,
)
from app.storage import get_storage


def _pontiac(**overrides: object) -> Municipality:
    values: dict[str, object] = {
        "name": "Pontiac",
        "country": "US",
        "subdomain": "pontiac",
        "languages": ["en"],
        "default_language": "en",
    }
    values.update(overrides)
    return Municipality(**values)


def test_municipality_table_is_registered() -> None:
    assert Base.metadata.tables["municipality"] is Municipality.__table__


@pytest.mark.parametrize(
    "value",
    [
        "pontiac",
        "abc",
        "a" * 63,
        "saint-louis",
        "town-2",
        "1890s",
        "a--b",  # double hyphens are allowed in a label
    ],
)
def test_valid_subdomains(value: str) -> None:
    assert check_subdomain(value) == value


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Pontiac", "pontiac"), ("PONTIAC", "pontiac"), ("  Saint-Louis ", "saint-louis")],
)
def test_uppercase_and_spaces_are_normalized(value: str, expected: str) -> None:
    assert check_subdomain(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "ab",  # too short
        "a" * 64,  # too long
        "-pontiac",
        "pontiac-",
        "pon tiac",
        "pon_tiac",
        "pontiac.il",
        "pontïac",
        "\uff50\uff4f\uff4e\uff54\uff49\uff41\uff43",  # full-width "pontiac"
        "xn--pontiac​",
    ],
)
def test_invalid_subdomains(value: str) -> None:
    with pytest.raises(InvalidMunicipalityError):
        check_subdomain(value)


@pytest.mark.parametrize(
    "value", ["admin", "www", "api", "mail", "static", "cdn", "tiles", "status", "docs", "help"]
)
def test_reserved_subdomains(value: str) -> None:
    assert value in RESERVED_SUBDOMAINS
    with pytest.raises(InvalidMunicipalityError, match="reserved"):
        check_subdomain(value)
    with pytest.raises(InvalidMunicipalityError, match="reserved"):
        check_subdomain(value.upper())


def test_reserved_names_are_lowercase_labels() -> None:
    # An entry in any other form could never match a checked subdomain.
    for name in RESERVED_SUBDOMAINS:
        assert re.fullmatch(r"[a-z0-9-]+", name), name


def test_the_model_checks_the_subdomain() -> None:
    assert _pontiac(subdomain="Pontiac").subdomain == "pontiac"
    with pytest.raises(InvalidMunicipalityError):
        _pontiac(subdomain="admin")
    municipality = _pontiac()
    with pytest.raises(InvalidMunicipalityError):
        municipality.subdomain = "not valid"


def test_the_storage_key_starts_as_the_subdomain_and_never_changes() -> None:
    municipality = _pontiac(subdomain="Pontiac")
    assert municipality.storage_key == "pontiac"

    municipality.subdomain = "pontiac-il"
    assert municipality.storage_key == "pontiac"

    municipality.storage_key = "pontiac"  # the same value is no change
    with pytest.raises(InvalidMunicipalityError, match="never changes"):
        municipality.storage_key = "pontiac-il"


def test_a_storage_key_can_be_given() -> None:
    assert _pontiac(storage_key="pontiac-2").storage_key == "pontiac-2"
    with pytest.raises(InvalidMunicipalityError):
        _pontiac(storage_key="_site")


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["nul", "con", "prn", "aux", "com1", "lpt9"])
async def test_device_names_are_valid_subdomains_but_not_storage_keys(name: str) -> None:
    town = _pontiac(subdomain=name.upper())
    assert town.subdomain == name
    assert town.storage_key == f"{name}-2"
    await get_storage().namespace(town.storage_key).ensure()
    with pytest.raises(InvalidMunicipalityError):
        _pontiac(storage_key=name)


@pytest.mark.parametrize(("value", "expected"), [("US", "US"), ("us", "US"), (" fr ", "FR")])
def test_valid_countries(value: str, expected: str) -> None:
    assert check_country(value) == expected


@pytest.mark.parametrize("value", ["", "USA", "U", "EU", "UN", "ZZ", "XK", "QQ", "1A"])
def test_invalid_countries(value: str) -> None:
    with pytest.raises(InvalidMunicipalityError):
        check_country(value)


def test_languages_keep_their_order_without_repeats() -> None:
    assert check_languages(["en", "fr-CA", "en", "zh-Hant"]) == ["en", "fr-CA", "zh-Hant"]


@pytest.mark.parametrize("value", [[], ["EN"], ["english"], ["en_US"], ["e"], [""]])
def test_invalid_languages(value: list[str]) -> None:
    with pytest.raises(InvalidMunicipalityError):
        check_languages(value)


def test_paid_features_come_from_the_plan_or_the_override() -> None:
    assert not _pontiac(plan=MunicipalityPlan.FREE, plan_override=False).has_paid_features
    assert _pontiac(plan=MunicipalityPlan.FREE, plan_override=True).has_paid_features
    assert _pontiac(plan=MunicipalityPlan.PAID, plan_override=False).has_paid_features
