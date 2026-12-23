"""Requests reach the right handler for their host (app/main.py, app/hosts.py)."""

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from starlette.types import Receive, Scope, Send

from app.auth.public import PUBLIC
from app.hosts import SiteKind, site_route
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), follow_redirects=False)


def get(client: TestClient, host: str, path: str = "/") -> tuple[int, str]:
    response = client.get(path, headers={"Host": host})
    return response.status_code, response.text


def heading(text: str) -> str:
    return text.split("<h1>", 1)[1].split("</h1>", 1)[0]


def test_each_site_reaches_its_placeholder(client: TestClient) -> None:
    for host, path, expected in [
        ("theold.town", "/", "The Old Town"),
        ("admin.theold.town", "/sign-in", "Sign in"),  # the dashboard needs a session
        ("pontiac.theold.town:8000", "/", "pontiac"),
    ]:
        status, text = get(client, host, path)
        assert (status, heading(text)) == (200, expected)


def test_sign_in_on_custom_admin_subdomain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_SUBDOMAIN", "Manage.")
    client = TestClient(create_app(), follow_redirects=False)
    status, text = get(client, "manage.theold.town", "/sign-in")
    assert (status, heading(text)) == (200, "Sign in")


@pytest.mark.parametrize("host", ["a.b.theold.town", "example.com", "127.0.0.1"])
def test_unknown_hosts_get_404(client: TestClient, host: str) -> None:
    assert get(client, host)[0] == 404


def test_malformed_host_gets_400(client: TestClient) -> None:
    assert get(client, "pon_tiac.theold.town")[0] == 400


def test_port_beyond_the_integer_conversion_limit_gets_400(client: TestClient) -> None:
    assert get(client, "theold.town:" + "9" * 4301, "/healthz")[0] == 400


def test_admin_route_is_404_on_a_municipality_host_and_vice_versa() -> None:
    app = create_app()
    admin = APIRouter(route_class=site_route(SiteKind.ADMIN), dependencies=[PUBLIC])
    municipality = APIRouter(route_class=site_route(SiteKind.MUNICIPALITY))

    # An admin GET and a public POST: a POST on the admin host needs a CSRF token.
    @admin.get("/upload")
    async def upload() -> str:
        return "admin"

    @municipality.post("/flags")
    async def flags() -> str:
        return "public"

    app.include_router(admin)
    app.include_router(municipality)
    client = TestClient(app)
    admin_host = {"Host": "admin.theold.town"}
    town_host = {"Host": "pontiac.theold.town"}

    assert client.get("/upload", headers=admin_host).json() == "admin"
    assert client.post("/flags", headers=town_host).json() == "public"
    # On the wrong host the route does not exist: 404, never 405.
    assert client.get("/upload", headers=town_host).status_code == 404
    assert client.post("/upload", headers=town_host).status_code == 404
    assert client.get("/flags", headers=admin_host).status_code == 404
    assert client.post("/flags", headers={"Host": "theold.town"}).status_code == 404


@pytest.mark.parametrize(
    "target",
    [
        "/some/page?x=1&y=2",
        "/year%231910?q=town",
        "/a%3Fb%2Fc?x=1",
        "/100%25?q=a%26b&q=c+d",
    ],
)
def test_www_redirects_to_the_apex(client: TestClient, target: str) -> None:
    response = client.get(target, headers={"Host": "www.theold.town:8000"})
    assert response.status_code == 301
    assert response.headers["location"] == f"http://theold.town:8000{target}"


def test_www_redirect_keeps_the_root_path_once() -> None:
    client = TestClient(create_app(), root_path="/town", follow_redirects=False)
    response = client.get("/town/a%2Fb", headers={"Host": "www.theold.town"})
    assert response.headers["location"] == "http://theold.town/town/a%2Fb"


def test_www_redirect_quotes_the_decoded_path_without_raw_path() -> None:
    app = create_app()

    async def without_raw_path(scope: Scope, receive: Receive, send: Send) -> None:
        scope.pop("raw_path")
        await app(scope, receive, send)

    client = TestClient(without_raw_path, root_path="/town", follow_redirects=False)
    response = client.get("/a%23b%3Fc%25?x=1", headers={"Host": "www.theold.town"})
    assert response.headers["location"] == "http://theold.town/town/a%23b%3Fc%25?x=1"


def test_www_redirect_uses_the_forwarded_scheme_behind_the_proxy(client: TestClient) -> None:
    # TestClient connects from "testclient", not a trusted proxy address, so use the
    # app directly with a trusted client address.
    app: FastAPI = client.app  # type: ignore[assignment]
    trusted = TestClient(app, follow_redirects=False, client=("127.0.0.1", 50000))
    response = trusted.get(
        "/",
        headers={
            "Host": "127.0.0.1:8000",
            "X-Forwarded-Host": "www.theold.town",
            "X-Forwarded-Proto": "https",
        },
    )
    assert response.status_code == 301
    assert response.headers["location"] == "https://theold.town/"


def test_forwarded_host_from_an_untrusted_client_is_ignored() -> None:
    client = TestClient(create_app(), client=("203.0.113.9", 50000))
    response = client.get(
        "/", headers={"Host": "theold.town", "X-Forwarded-Host": "admin.theold.town"}
    )
    assert "layout-public" in response.text
