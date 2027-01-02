"""Municipality sites answer by the municipality's state (app/hosts.py), with the
database lookup stubbed. The real lookup is tested in
tests/integration/test_municipalities.py."""

import time
import uuid
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from i18nsupport import pseudo, write_catalogs
from sqlalchemy.ext.asyncio import AsyncSession

from app import hosts
from app.config import Settings, get_settings
from app.db import utc_now
from app.hosts import (
    HostedMunicipality,
    HostLookup,
    MunicipalityHostCache,
    check_preview_token,
    forget_municipality_hosts,
    preview_token,
)
from app.main import create_app
from app.models.municipality import MunicipalityStatus

PONTIAC_ID = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
TOWN = "https://pontiac.theold.town"


def pontiac(status: MunicipalityStatus) -> HostLookup:
    return HostLookup(
        HostedMunicipality(
            id=PONTIAC_ID,
            name="Pontiac",
            subdomain="pontiac",
            status=status,
            languages=("en",),
            default_language="en",
            storage_key="pontiac",
        )
    )


class Lookups:
    """Stands in for the database: what each subdomain is, and how often it was asked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.found: dict[str, HostLookup] = {}
        self.asked: list[str] = []
        monkeypatch.setattr(hosts, "look_up_host", self.look_up)

    async def look_up(self, _db: AsyncSession, subdomain: str) -> HostLookup:
        self.asked.append(subdomain)
        return self.found.get(subdomain, HostLookup())


@pytest.fixture
def lookups(monkeypatch: pytest.MonkeyPatch) -> Lookups:
    return Lookups(monkeypatch)


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url=TOWN, follow_redirects=False)


def heading(text: str) -> str:
    return text.split("<h1>", 1)[1].split("</h1>", 1)[0]


# Each state


def test_a_published_municipality_is_shown(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.PUBLISHED)
    response = client.get("/")
    assert (response.status_code, heading(response.text)) == (200, "Pontiac")
    assert "preview-notice" not in response.text
    assert "X-Robots-Tag" not in response.headers


def test_town_languages_and_cookies(lookups: Lookups, tmp_path: Path) -> None:
    catalogs = write_catalogs(tmp_path, {"fr": True, "es": True, "de": False})
    town = pontiac(MunicipalityStatus.PUBLISHED).municipality
    assert town
    lookups.found["pontiac"] = HostLookup(
        replace(town, languages=("en", "fr", "de"), default_language="fr")
    )
    client = TestClient(create_app(catalogs=catalogs), base_url=TOWN, follow_redirects=False)
    for headers in ({}, {"Cookie": "lang=es", "Accept-Language": "en"}):
        page = client.get("/", headers=headers)
        assert "set-cookie" not in page.headers
        assert '<html lang="fr"' in page.text and pseudo("Photo map") in page.text
        header, rest = page.text.split("</header>")
        assert "language-switcher" not in rest
        assert header.count("<option ") == 2
        assert '<option value="en"' in header
        assert '<option value="fr" lang="fr" selected>' in header
    assert '<html lang="en"' in client.get("/", headers={"Accept-Language": "en-US"}).text
    for unsupported in ("es", "de"):
        assert "set-cookie" not in client.post("/language", data={"lang": unsupported}).headers
    choice = client.post("/language", data={"lang": "en"})
    assert list(choice.cookies) == ["lang"]
    assert "set-cookie" not in client.post("/language", data={"lang": "en"}).headers
    assert '<html lang="en"' in client.get("/").text


def test_search_limit_in_preview(
    lookups: Lookups, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    town = pontiac(MunicipalityStatus.DRAFT).municipality
    assert town
    lookups.found["pontiac"] = HostLookup(replace(town, languages=("en", "fr")))
    settings.search_requests_per_minute = 1
    app = create_app(settings, write_catalogs(tmp_path, {"fr": True}))
    client = TestClient(app, base_url=TOWN)
    preview = "?preview=" + preview_token(town.id, settings)
    now = 100.0
    monkeypatch.setattr("app.public.search.monotonic", lambda: now)
    assert client.get("/search" + preview).status_code == 200
    now += 59.5
    page = client.get(
        "/search" + preview + "&q=Depot", headers={"Accept": "text/html", "Accept-Language": "fr"}
    )
    assert page.status_code == 429
    assert page.headers["retry-after"] == "1"
    assert page.headers["x-robots-tag"] == "noindex"
    assert heading(page.text) == pseudo("Too many searches")
    assert pseudo("Try again in %(count)s second.") % {"count": 1} in page.text
    assert f'href="/photos{preview}"' in page.text


def test_preview_navigation(lookups: Lookups, settings: Settings, tmp_path: Path) -> None:
    town = pontiac(MunicipalityStatus.DRAFT).municipality
    assert town
    lookups.found["pontiac"] = HostLookup(replace(town, languages=("en", "fr")))
    app = create_app(settings, write_catalogs(tmp_path, {"fr": True}))
    client = TestClient(app, base_url=TOWN, follow_redirects=False)
    query = "?preview=" + preview_token(town.id, settings)
    page = client.get("/" + query)
    assert "set-cookie" not in page.headers
    assert f'href="/{query}#map"' in page.text
    search = page.text.split('action="/search"', 1)[1].split("</form>", 1)[0]
    assert f'name="preview" value="{query.removeprefix("?preview=")}"' in search
    assert "map.js" not in page.text and "maplibre" not in page.text
    assert f'href="/photos{query}"' in page.text
    photos = client.get("/photos" + query)
    assert photos.status_code == 200 and photos.headers["cache-control"] == "no-store"
    assert photos.headers["x-robots-tag"] == "noindex"
    assert f'href="/{query}#map"' in photos.text
    assert client.get("/photos").status_code == 404
    assert f'<link rel="canonical" href="{TOWN}/">' in page.text
    assert f'action="/language{query}"' in page.text
    assert f'name="next" value="/{query}"' in page.text
    assert client.post("/language", data={"lang": "fr"}).status_code == 404
    change = client.post("/language" + query, data={"lang": "fr", "next": "/" + query})
    assert change.headers["location"] == "/" + query
    assert change.headers["cache-control"] == "no-store"
    assert change.headers["x-robots-tag"] == "noindex"
    for kind in ("privacy", "terms", "cookies", "copyright", "accessibility"):
        path = f"/policies/{kind}"
        assert f'href="{path}{query}"' in page.text
        assert client.get(path).status_code == 404
        policy = client.get(path + query)
        assert policy.status_code == 200
        assert "set-cookie" not in policy.headers
        assert '<html lang="fr"' in policy.text
        assert f'<link rel="canonical" href="{TOWN}{path}">' in policy.text
        assert policy.headers["x-robots-tag"] == "noindex"
        assert policy.headers["cache-control"] == "no-store"
        assert f'href="/{query}"' in policy.text


def test_a_draft_is_not_found(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.DRAFT)
    response = client.get("/")
    assert response.status_code == 404
    assert "Page not found" in response.text


def test_a_draft_with_a_preview_token_is_shown_as_a_preview(
    lookups: Lookups, client: TestClient, settings: Settings
) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.DRAFT)
    response = client.get("/", params={"preview": preview_token(PONTIAC_ID, settings)})
    assert (response.status_code, heading(response.text)) == (200, "Pontiac")
    assert "Preview: this site is a draft" in response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Robots-Tag"] == "noindex"


def test_a_draft_with_an_expired_preview_token_is_not_found(
    lookups: Lookups, client: TestClient, settings: Settings
) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.DRAFT)
    two_hours_ago = time.time() - 2 * 3600
    token = preview_token(PONTIAC_ID, settings, now=two_hours_ago)
    assert client.get("/", params={"preview": token}).status_code == 404


def test_a_draft_with_an_oversized_preview_expiry_is_not_found(
    lookups: Lookups, client: TestClient
) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.DRAFT)
    response = client.get("/", params={"preview": "9" * 4301 + ".abc"})
    assert response.status_code == 404
    assert "Page not found" in response.text


def test_another_municipalitys_preview_token_does_not_work(
    lookups: Lookups, client: TestClient, settings: Settings
) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.DRAFT)
    token = preview_token(uuid.uuid4(), settings)
    assert client.get("/", params={"preview": token}).status_code == 404


def test_an_archived_municipality_is_gone(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.ARCHIVED)
    response = client.get("/")
    assert response.status_code == 410
    assert "<h1>Site no longer available</h1>" in response.text
    assert "layout-public" in response.text


def test_an_archived_municipality_has_no_preview(
    lookups: Lookups, client: TestClient, settings: Settings
) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.ARCHIVED)
    token = preview_token(PONTIAC_ID, settings)
    assert client.get("/", params={"preview": token}).status_code == 410


def test_an_unknown_subdomain_is_not_found(lookups: Lookups, client: TestClient) -> None:
    assert client.get("/").status_code == 404
    assert lookups.asked == ["pontiac"]


def test_an_old_subdomain_redirects_to_the_new_one(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = HostLookup(
        redirect_to="pontiac-il", redirect_until=utc_now() + timedelta(days=1)
    )
    response = client.get("/?lang=en")
    assert (response.status_code, response.headers["location"]) == (
        301,
        "https://pontiac-il.theold.town/?lang=en",
    )


def test_a_cached_redirect_ends_when_it_expires(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = HostLookup(
        redirect_to="pontiac-il", redirect_until=utc_now() - timedelta(seconds=1)
    )
    assert client.get("/").status_code == 404


# The cache


def test_lookups_are_cached(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.PUBLISHED)
    for _ in range(3):
        assert client.get("/").status_code == 200
    client.get("https://nowhere.theold.town/")
    client.get("https://nowhere.theold.town/")
    assert lookups.asked == ["pontiac", "nowhere"]


def test_forgetting_the_hosts_shows_a_status_change(lookups: Lookups, client: TestClient) -> None:
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.PUBLISHED)
    assert client.get("/").status_code == 200
    lookups.found["pontiac"] = pontiac(MunicipalityStatus.ARCHIVED)
    assert client.get("/").status_code == 200  # still cached
    forget_municipality_hosts(Request({"type": "http", "app": client.app}))
    assert client.get("/").status_code == 410


@pytest.mark.parametrize(
    ("before", "after", "expected_status"),
    [
        pytest.param(
            pontiac(MunicipalityStatus.PUBLISHED),
            pontiac(MunicipalityStatus.DRAFT),
            404,
            id="unpublish",
        ),
        pytest.param(HostLookup(), pontiac(MunicipalityStatus.PUBLISHED), 200, id="create"),
    ],
)
def test_in_flight_lookup_cannot_restore_a_stale_result(
    lookups: Lookups,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    before: HostLookup,
    after: HostLookup,
    expected_status: int,
) -> None:
    lookups.found["pontiac"] = before

    async def lookup_during_save(db: AsyncSession, subdomain: str) -> HostLookup:
        result = await lookups.look_up(db, subdomain)
        if len(lookups.asked) == 1:
            # The save commits after the read but before the resolver caches it.
            lookups.found[subdomain] = after
            forget_municipality_hosts(Request({"type": "http", "app": client.app}))
        return result

    monkeypatch.setattr(hosts, "look_up_host", lookup_during_save)
    client.get("/")
    assert client.get("/").status_code == expected_status
    assert client.get("/").status_code == expected_status
    assert lookups.asked == ["pontiac", "pontiac"]


def test_cache_entries_expire() -> None:
    now = [100.0]
    cache = MunicipalityHostCache(ttl=30, clock=lambda: now[0])
    cache.put("pontiac", HostLookup())
    now[0] += 29.9
    assert cache.get("pontiac") == HostLookup()
    now[0] += 0.1
    assert cache.get("pontiac") is None
    assert len(cache) == 0


def test_the_cache_keeps_the_most_recently_used() -> None:
    cache = MunicipalityHostCache(size=2)
    cache.put("a", HostLookup())
    cache.put("b", HostLookup())
    cache.get("a")
    cache.put("c", HostLookup())
    assert (cache.get("a"), cache.get("b"), cache.get("c")) == (HostLookup(), None, HostLookup())


def test_each_app_has_its_own_cache(settings: Settings) -> None:
    first, second = create_app(settings), create_app(settings)
    assert first.state.municipality_hosts is not second.state.municipality_hosts


# Preview tokens


def test_a_preview_token_works_until_it_expires(settings: Settings) -> None:
    now = 1_800_000_000.0
    token = preview_token(PONTIAC_ID, settings, now=now)
    assert check_preview_token(token, PONTIAC_ID, settings, now=now + 59 * 60)
    assert not check_preview_token(token, PONTIAC_ID, settings, now=now + 60 * 60)


def test_preview_expiry_allows_at_most_19_digits(settings: Settings) -> None:
    token = preview_token(PONTIAC_ID, settings, now=10**18)
    assert check_preview_token(token, PONTIAC_ID, settings)
    assert not check_preview_token("0" + token, PONTIAC_ID, settings)


@pytest.mark.parametrize(
    "token",
    ["", "garbage", "1.", ".abc", "١٢٣.abc", "9999999999.abc"],
)
def test_malformed_preview_tokens_are_refused(token: str, settings: Settings) -> None:
    assert not check_preview_token(token, PONTIAC_ID, settings)


def test_a_changed_expiry_breaks_the_token(settings: Settings) -> None:
    expires, signature = preview_token(PONTIAC_ID, settings).split(".")
    later = f"{int(expires) + 3600}.{signature}"
    assert not check_preview_token(later, PONTIAC_ID, settings)
