"""Host header parsing and site classification (app/hosts.py)."""

import pytest

from app.config import Settings, get_settings
from app.hosts import MalformedHostError, Site, SiteKind, parse_host, resolve_site


@pytest.fixture
def settings() -> Settings:
    return get_settings()  # BASE_DOMAIN is the default, theold.town


@pytest.mark.parametrize(
    ("header", "kind", "subdomain", "port"),
    [
        ("theold.town", SiteKind.APEX, None, None),
        ("www.theold.town", SiteKind.WWW, None, None),
        ("admin.theold.town", SiteKind.ADMIN, None, None),
        ("pontiac.theold.town", SiteKind.MUNICIPALITY, "pontiac", None),
        ("royal-oak.theold.town", SiteKind.MUNICIPALITY, "royal-oak", None),
        ("a.b.theold.town", SiteKind.UNKNOWN, None, None),
        ("www.admin.theold.town", SiteKind.UNKNOWN, None, None),
        ("example.com", SiteKind.UNKNOWN, None, None),
        ("theold.town.example.com", SiteKind.UNKNOWN, None, None),
        ("eviltheold.town", SiteKind.UNKNOWN, None, None),
        ("127.0.0.1", SiteKind.UNKNOWN, None, None),
        ("[::1]:8000", SiteKind.UNKNOWN, None, 8000),
        # Ports
        ("theold.town:8000", SiteKind.APEX, None, 8000),
        ("theold.town:65535", SiteKind.APEX, None, 65535),
        ("admin.theold.town:443", SiteKind.ADMIN, None, 443),
        ("pontiac.theold.town:8000", SiteKind.MUNICIPALITY, "pontiac", 8000),
        # Upper case, a trailing dot and spaces
        ("ADMIN.TheOld.Town", SiteKind.ADMIN, None, None),
        ("Pontiac.THEOLD.TOWN:8000", SiteKind.MUNICIPALITY, "pontiac", 8000),
        ("pontiac.theold.town.", SiteKind.MUNICIPALITY, "pontiac", None),
        (" theold.town ", SiteKind.APEX, None, None),
    ],
)
def test_classification(
    settings: Settings, header: str, kind: SiteKind, subdomain: str | None, port: int | None
) -> None:
    site = resolve_site(header, settings)
    assert (site.kind, site.subdomain, site.port) == (kind, subdomain, port)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        ":8000",
        "theold.town:",
        "theold.town:0",
        "theold.town:65536",
        "theold.town:000080",
        "theold.town:80a",
        "theold.town:\uff18\uff10",  # full-width digits
        "pontiac..theold.town",
        "-pontiac.theold.town",
        "pontiac-.theold.town",
        "pon_tiac.theold.town",
        "pontiac.theold.town/x",
        "user@pontiac.theold.town",
        "pontïac.theold.town",
        "a" * 64 + ".theold.town",
        ".".join(["a"] * 127) + ".theold.town",
        "[::1",
        "[nonsense]",
        "[::1]x",
    ],
)
def test_malformed_hosts_are_refused(settings: Settings, header: str | None) -> None:
    with pytest.raises(MalformedHostError):
        resolve_site(header, settings)


def test_parse_host_keeps_ipv6_address() -> None:
    assert parse_host("[::1]:8000") == ("::1", 8000)


def test_localhost_development_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASE_DOMAIN", "localhost")
    get_settings.cache_clear()
    settings = get_settings()
    assert resolve_site("localhost", settings).kind is SiteKind.APEX
    assert resolve_site("admin.localhost:8000", settings) == Site(
        SiteKind.ADMIN, "admin.localhost", 8000
    )
    assert resolve_site("anything.localhost", settings).subdomain == "anything"


def test_custom_admin_subdomain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_SUBDOMAIN", "manage")
    get_settings.cache_clear()
    settings = get_settings()
    assert resolve_site("manage.theold.town", settings).kind is SiteKind.ADMIN
    assert resolve_site("admin.theold.town", settings).kind is SiteKind.MUNICIPALITY
