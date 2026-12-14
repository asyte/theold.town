"""Security headers on every response (app/security_headers.py)."""

from collections.abc import Mapping

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from app.auth.public import PUBLIC
from app.main import create_app
from app.security_headers import CONTENT_SECURITY_POLICY

EXPECTED = {
    "content-security-policy": CONTENT_SECURITY_POLICY,
    "referrer-policy": "strict-origin-when-cross-origin",
    "x-content-type-options": "nosniff",
    "cross-origin-opener-policy": "same-origin",
}


def make_app() -> FastAPI:
    app = create_app()

    @app.get("/broken", dependencies=[PUBLIC])  # open on the admin host too
    async def broken() -> None:
        raise RuntimeError("boom")

    @app.get("/nearby")
    async def nearby(response: Response) -> str:
        response.headers["Permissions-Policy"] = "geolocation=(self)"
        return "ok"

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(make_app(), raise_server_exceptions=False, follow_redirects=False)


def assert_security_headers(headers: Mapping[str, str]) -> None:
    for name, value in EXPECTED.items():
        assert headers[name] == value, name
    assert "camera=()" in headers["permissions-policy"]
    assert "geolocation=()" in headers["permissions-policy"]


@pytest.mark.parametrize(
    ("host", "path", "status"),
    [
        ("theold.town", "/", 200),
        ("pontiac.theold.town", "/", 200),
        ("admin.theold.town", "/", 303),  # to the sign-in page
        ("admin.theold.town", "/sign-in", 200),
        ("theold.town", "/no-such-page", 404),
        ("admin.theold.town", "/broken", 500),
        ("example.com", "/", 404),
        ("pon_tiac.theold.town", "/", 400),
        ("www.theold.town", "/", 301),
        ("theold.town", "/static/css/base.css", 200),
    ],
)
def test_every_response_has_the_security_headers(
    client: TestClient, host: str, path: str, status: int
) -> None:
    response = client.get(path, headers={"Host": host})
    assert response.status_code == status
    assert_security_headers(response.headers)


def test_csp_allows_no_third_party_origins() -> None:
    allowed = {"'self'", "'none'", "data:"}
    directives = {part.split()[0]: part.split()[1:] for part in CONTENT_SECURITY_POLICY.split("; ")}
    assert directives["default-src"] == ["'self'"]
    for name, sources in directives.items():
        assert sources, name
        assert set(sources) <= allowed, (name, sources)
    # No inline or evaluated script, and no plugins or framing.
    assert directives["script-src"] == ["'self'"]
    assert directives["object-src"] == ["'none'"]
    assert directives["frame-ancestors"] == ["'none'"]


def test_no_hsts_over_plain_http(client: TestClient) -> None:
    response = client.get("/", headers={"Host": "theold.town"})
    assert "strict-transport-security" not in response.headers


@pytest.mark.parametrize("path", ["/", "/broken"])
def test_hsts_over_https_behind_the_proxy(path: str) -> None:
    client = TestClient(make_app(), raise_server_exceptions=False, client=("127.0.0.1", 50000))
    response = client.get(path, headers={"Host": "theold.town", "X-Forwarded-Proto": "https"})
    assert response.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"


def test_a_route_can_allow_a_feature(client: TestClient) -> None:
    response = client.get("/nearby", headers={"Host": "theold.town"})
    assert response.headers["permissions-policy"] == "geolocation=(self)"
    assert response.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
