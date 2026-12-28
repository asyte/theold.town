"""Base layouts and error pages (app/templates/, app/errors.py)."""

import re
from html.parser import HTMLParser

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.auth.public import PUBLIC
from app.config import load_settings
from app.main import create_app
from app.templating import text_direction

ADMIN = "admin.theold.town"
TOWN = "pontiac.theold.town"
APEX = "theold.town"


class Page(HTMLParser):
    """The tags of a page, with their attributes, in document order."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def first(self, tag: str) -> dict[str, str | None]:
        return next(attrs for name, attrs in self.tags if name == tag)

    def names(self) -> list[str]:
        return [name for name, _ in self.tags]

    def resource_urls(self) -> list[str]:
        """Every URL the page loads by itself (not links the visitor follows)."""
        urls = []
        for name, attrs in self.tags:
            if name == "link" and attrs.get("rel") == "canonical":
                continue  # metadata, never fetched
            if name in ("link", "script", "img", "iframe", "source") and (
                url := attrs.get("href") or attrs.get("src")
            ):
                urls.append(url)
        return urls


def app_with_failing_routes() -> FastAPI:
    app = create_app()

    @app.get("/gone", dependencies=[PUBLIC])  # open on the admin host too
    async def gone() -> None:
        raise HTTPException(status_code=410)

    @app.get("/broken", dependencies=[PUBLIC])  # open on the admin host too
    async def broken() -> None:
        raise RuntimeError("boom")

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(app_with_failing_routes(), raise_server_exceptions=False)


ALL_PAGES = [
    (APEX, "/", 200),
    (TOWN, "/", 200),
    (ADMIN, "/", 200),
    (APEX, "/no-such-page", 404),
    (TOWN, "/gone", 410),
    (TOWN, "/broken", 500),
    (ADMIN, "/no-such-page", 404),
    (ADMIN, "/gone", 410),
    (ADMIN, "/broken", 500),
]


@pytest.mark.parametrize(("host", "path", "status"), ALL_PAGES)
def test_pages_have_lang_skip_link_and_landmarks(
    client: TestClient, host: str, path: str, status: int
) -> None:
    response = client.get(path, headers={"Host": host})
    assert response.status_code == status
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    page = Page(response.text)

    assert page.first("html") == {"lang": "en", "dir": "ltr"}
    assert page.first("meta") == {"charset": "utf-8"}
    assert ("meta", {"name": "viewport", "content": "width=device-width, initial-scale=1"}) in (
        page.tags
    )
    # The skip link is the first thing in the body and points at <main>.
    body = page.names().index("body")
    assert page.tags[body + 1] == ("a", {"class": "skip-link", "href": "#main"})
    assert page.first("main")["id"] == "main"
    for landmark in ("header", "nav", "main", "footer"):
        assert page.names().count(landmark) == 1, landmark
    assert page.first("nav")["aria-label"]
    assert page.names().count("h1") == 1


@pytest.mark.parametrize(("host", "path", "status"), ALL_PAGES)
def test_pages_load_only_their_own_resources(
    client: TestClient, host: str, path: str, status: int
) -> None:
    page = Page(client.get(path, headers={"Host": host}).text)
    urls = page.resource_urls()
    assert urls
    assert all(url.startswith("/static/") for url in urls), urls


@pytest.mark.parametrize(
    ("host", "layout"), [(APEX, "layout-public"), (TOWN, "layout-public"), (ADMIN, "layout-admin")]
)
@pytest.mark.parametrize(
    ("path", "status", "title"),
    [
        ("/no-such-page", 404, "Page not found"),
        ("/gone", 410, "Page removed"),
        ("/broken", 500, "Something went wrong"),
    ],
)
def test_error_pages_use_the_site_layout_and_status(
    client: TestClient, host: str, layout: str, path: str, status: int, title: str
) -> None:
    response = client.get(path, headers={"Host": host})
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert Page(response.text).first("body")["class"] == layout
    assert f"<h1>{title}</h1>" in response.text
    assert "boom" not in response.text  # never shows the exception


def test_unknown_host_gets_the_public_404_page(client: TestClient) -> None:
    response = client.get("/", headers={"Host": "example.com"})
    assert response.status_code == 404
    assert "<h1>Page not found</h1>" in response.text


def test_public_footer_links_to_a_revision_or_configured_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = "http://pontiac.theold.town:8000/"
    page = TestClient(create_app()).get(host)
    assert re.search(r'href="https://github\.com/asyte/theold\.town/tree/[0-9a-f]{40}"', page.text)
    assert 'href="http://theold.town:8000/#about"' in page.text
    assert 'href="https://www.openstreetmap.org/copyright"' in page.text
    source = "https://example.org/releases/42.tar.gz"
    monkeypatch.setenv("SOURCE_CODE_URL", source)
    custom = TestClient(create_app(load_settings(env_file=None))).get(host)
    assert f'href="{source}"' in custom.text


def test_other_http_errors_keep_the_default_answer(client: TestClient) -> None:
    response = client.post("/", headers={"Host": APEX})
    assert response.status_code == 405
    assert response.json() == {"detail": "Method Not Allowed"}


def test_admin_pages_are_not_indexed(client: TestClient) -> None:
    page = Page(client.get("/", headers={"Host": ADMIN}).text)
    assert ("meta", {"name": "robots", "content": "noindex, nofollow"}) in page.tags


def test_api_docs_are_off(client: TestClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path, headers={"Host": APEX}).status_code == 404


@pytest.mark.parametrize(
    ("lang", "direction"), [("en", "ltr"), ("fr-CA", "ltr"), ("ar", "rtl"), ("he-IL", "rtl")]
)
def test_text_direction(lang: str, direction: str) -> None:
    assert text_direction(lang) == direction
