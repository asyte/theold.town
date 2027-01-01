"""The admin host's CSRF check and cookies (app/auth/csrf.py, cookies.py, middleware.py).

Sessions themselves need the database: tests/integration/test_sessions.py.
"""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.auth import cookies
from app.auth.csrf import csrf_token, token_for
from app.auth.middleware import MAX_FORM_BYTES
from app.auth.public import PUBLIC
from app.auth.sessions import start_session
from app.auth.useragent import summarize
from app.config import Settings, get_settings
from app.hosts import Site, SiteKind, site_route
from app.main import create_app
from app.models.user import User

ADMIN = "admin.theold.town"
ADMIN_ORIGIN = f"https://{ADMIN}"


def build_app(settings: Settings | None = None) -> FastAPI:
    """The app with test routes on the admin host and on the public sites."""
    app = create_app(settings or get_settings())
    app.state.posts = 0
    # Open without signing in: these tests are about the CSRF check, not sessions.
    admin = APIRouter(route_class=site_route(SiteKind.ADMIN), dependencies=[PUBLIC])
    public = APIRouter(route_class=site_route(SiteKind.APEX, SiteKind.MUNICIPALITY))

    @admin.get("/test/token")
    @public.get("/test/token")
    async def token(request: Request) -> PlainTextResponse:
        return PlainTextResponse(csrf_token(request))

    @admin.post("/test/echo")
    @public.post("/test/echo")
    async def echo(request: Request) -> PlainTextResponse:
        request.app.state.posts += 1
        return PlainTextResponse((await request.body()).decode())

    app.include_router(admin)
    app.include_router(public)
    return app


@pytest.fixture
def app() -> FastAPI:
    return build_app()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=ADMIN_ORIGIN, follow_redirects=False) as client:
        yield client


def fetch_token(client: TestClient) -> str:
    response = client.get("/test/token")
    assert response.status_code == 200
    return response.text


def set_cookies(response: object) -> list[str]:
    return response.headers.get_list("set-cookie")  # type: ignore[attr-defined,no-any-return]


# --- Cookies ------------------------------------------------------------------------


def test_csrf_cookie_has_the_full_form_in_production(client: TestClient) -> None:
    response = client.get("/test/token")
    [cookie] = set_cookies(response)
    name, _, rest = cookie.partition("=")
    value, *attributes = (part.strip() for part in rest.split(";"))
    assert name == "__Host-csrf"
    assert sorted(attributes) == ["HttpOnly", "Path=/", "SameSite=Lax", "Secure"]
    assert response.text == token_for(value, get_settings())


@pytest.mark.parametrize(
    ("base_url", "headers"),
    [
        ("http://admin.theold.town", {}),
        ("http://admin.theold.town", {"X-Forwarded-Proto": "http"}),
        ("https://admin.theold.town", {"X-Forwarded-Proto": "http"}),
    ],
)
def test_full_form_whatever_the_scheme(base_url: str, headers: dict[str, str]) -> None:
    with TestClient(build_app(), base_url=base_url) as client:
        [cookie] = set_cookies(client.get("/test/token", headers=headers))
    assert cookie.startswith("__Host-csrf=")
    assert "; Secure" in cookie


def test_localhost_drops_prefix_and_secure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASE_DOMAIN", "localhost")
    get_settings.cache_clear()
    with TestClient(build_app(), base_url="http://admin.localhost:8000") as client:
        [cookie] = set_cookies(client.get("/test/token"))
    name, _, rest = cookie.partition("=")
    attributes = sorted(part.strip() for part in rest.split(";")[1:])
    assert name == "csrf"
    assert attributes == ["HttpOnly", "Path=/", "SameSite=Lax"]


def test_deleting_a_cookie_expires_it() -> None:
    header = cookies.set_cookie_header("__Host-session", None, get_settings())
    assert header.startswith('__Host-session=""; ')
    for part in ("Max-Age=0", "expires=Thu, 01 Jan 1970", "Path=/", "Secure", "HttpOnly"):
        assert part in header


def test_existing_csrf_cookie_is_kept(client: TestClient) -> None:
    first = fetch_token(client)
    response = client.get("/test/token")
    assert response.text == first
    assert set_cookies(response) == []


def test_session_cookie_takes_precedence(client: TestClient) -> None:
    fetch_token(client)
    client.cookies.set("__Host-session", "some-session-token")
    assert fetch_token(client) == token_for("some-session-token", get_settings())


@pytest.mark.parametrize("host", ["theold.town", "pontiac.theold.town"])
def test_public_hosts_get_no_cookie_and_no_check(app: FastAPI, host: str) -> None:
    with TestClient(app, base_url=f"https://{host}") as client:
        response = client.get("/test/token")
        assert (response.text, set_cookies(response)) == ("", [])
        response = client.post(
            "/test/echo", data={"a": "1"}, headers={"Origin": "https://evil.example"}
        )
        assert (response.status_code, set_cookies(response)) == (200, [])
        assert set_cookies(client.get("/")) == []


def test_sessions_are_refused_off_the_admin_host(app: FastAPI) -> None:
    site = Site(SiteKind.MUNICIPALITY, "pontiac.theold.town", subdomain="pontiac")
    request = Request({"type": "http", "headers": [], "app": app, "state": {"site": site}})
    with pytest.raises(RuntimeError, match="admin host"):
        asyncio.run(start_session(None, request, User()))  # type: ignore[arg-type]


# --- The CSRF check -----------------------------------------------------------------


def test_form_with_the_token_reaches_the_route_unchanged(client: TestClient) -> None:
    token = fetch_token(client)
    response = client.post("/test/echo", data={"csrf_token": token, "name": "Grand Rapids"})
    assert response.status_code == 200
    assert response.text == f"csrf_token={token}&name=Grand+Rapids"


def test_token_in_the_header(client: TestClient) -> None:
    token = fetch_token(client)
    response = client.post("/test/echo", json={"a": 1}, headers={"X-CSRF-Token": token})
    assert (response.status_code, response.text) == (200, '{"a":1}')


@pytest.mark.parametrize(
    "send",
    [
        {"data": {"name": "x"}},
        {"data": {"csrf_token": "wrong", "name": "x"}},
        {"data": {"csrf_token": "", "name": "x"}},
        {"json": {"csrf_token": "x"}},
        {"content": b""},
    ],
)
def test_post_without_a_valid_token_is_refused(
    app: FastAPI, client: TestClient, send: dict[str, object]
) -> None:
    fetch_token(client)
    response = client.post("/test/echo", **send)  # type: ignore[arg-type]
    assert response.status_code == 403
    assert "Request refused" in response.text
    assert app.state.posts == 0


def test_multipart_needs_the_header(app: FastAPI, client: TestClient) -> None:
    """Multipart bodies are not read for the token: uploads send it in the header."""
    token = fetch_token(client)
    files = {"photo": ("a.jpg", b"jpeg")}
    response = client.post("/test/echo", files=files, data={"csrf_token": token})
    assert response.status_code == 403
    response = client.post("/test/echo", files=files, headers={"X-CSRF-Token": token})
    assert response.status_code == 200


def test_token_for_another_cookie_is_refused(app: FastAPI, client: TestClient) -> None:
    fetch_token(client)
    other = token_for("someone-elses-cookie", get_settings())
    assert client.post("/test/echo", data={"csrf_token": other}).status_code == 403


def test_token_without_its_cookie_is_refused(app: FastAPI, client: TestClient) -> None:
    token = fetch_token(client)
    client.cookies.clear()
    assert client.post("/test/echo", data={"csrf_token": token}).status_code == 403


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_every_unsafe_method_is_checked(client: TestClient, method: str) -> None:
    fetch_token(client)
    assert client.request(method, "/test/echo").status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "https://pontiac.theold.town"},
        {"Origin": "http://admin.theold.town"},  # another scheme
        {"Origin": "https://admin.theold.town:8443"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
def test_foreign_origin_is_refused_even_with_the_token(
    app: FastAPI, client: TestClient, headers: dict[str, str]
) -> None:
    token = fetch_token(client)
    response = client.post("/test/echo", data={"csrf_token": token}, headers=headers)
    assert response.status_code == 403
    assert app.state.posts == 0


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": ADMIN_ORIGIN},
        {"Origin": "HTTPS://Admin.theold.town:443"},
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        {"Origin": ADMIN_ORIGIN, "Sec-Fetch-Site": "same-origin"},
    ],
)
def test_own_origin_is_accepted(client: TestClient, headers: dict[str, str]) -> None:
    token = fetch_token(client)
    response = client.post("/test/echo", data={"csrf_token": token}, headers=headers)
    assert response.status_code == 200


def test_oversized_form_is_refused(client: TestClient) -> None:
    fetch_token(client)
    response = client.post("/test/echo", data={"text": "x" * (MAX_FORM_BYTES + 1)})
    assert response.status_code == 413


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("/municipalities/new", "outline"),
        ("/municipalities/00000000-0000-0000-0000-000000000001/map", "tile_areas"),
        ("/photos/00000000-0000-0000-0000-000000000001/edit", "text"),
        ("/photos/00000000-0000-0000-0000-000000000001/preview", "text"),
    ],
)
def test_only_the_named_field_gets_extra_space_and_still_needs_csrf(
    client: TestClient, path: str, field: str
) -> None:
    token = fetch_token(client)
    large = "x" * (MAX_FORM_BYTES + 1)
    assert client.post(path, data={field: large, "csrf_token": "wrong"}).status_code == 403
    assert client.post(path, data={"description": large, "csrf_token": token}).status_code == 413
    assert client.post("/test/echo", data={field: large, "csrf_token": token}).status_code == 413


def test_geometry_form_has_a_total_limit_even_with_a_token_header(client: TestClient) -> None:
    from app.admin.municipalities import MAX_OUTLINE_FORM_BYTES

    headers = {"X-CSRF-Token": fetch_token(client)}
    response = client.post(
        "/municipalities/new", data={"outline": "x" * MAX_OUTLINE_FORM_BYTES}, headers=headers
    )
    assert response.status_code == 413


def test_safe_methods_are_not_checked(client: TestClient) -> None:
    assert client.get("/test/token", headers={"Origin": "https://evil.example"}).status_code == 200


def test_sign_out_needs_the_token(client: TestClient) -> None:
    response = client.post("/sign-out")
    assert response.status_code == 403


def test_sign_out_is_only_on_the_admin_host(app: FastAPI) -> None:
    with TestClient(app, base_url="https://theold.town") as client:
        assert client.post("/sign-out").status_code == 404


# --- Helpers --------------------------------------------------------------------------


def test_read_cookie() -> None:
    headers = Headers(raw=[(b"cookie", b'a=1; __Host-session="tok"; empty=')])
    assert cookies.read_cookie(headers, "__Host-session") == "tok"
    assert cookies.read_cookie(headers, "empty") is None
    assert cookies.read_cookie(headers, "missing") is None


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Firefox on Windows",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
            " Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
            "Edge on Windows",
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"
            " (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
            "Safari on macOS",
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15"
            " (KHTML, like Gecko) CriOS/131.0 Mobile/15E148 Safari/604.1",
            "Chrome on iOS",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko)"
            " Chrome/131.0.0.0 Mobile Safari/537.36",
            "Chrome on Android",
        ),
        ("curl/8.5.0", "Unknown browser on unknown system"),
        ("", None),
        (None, None),
    ],
)
def test_user_agent_summary(header: str | None, expected: str | None) -> None:
    assert summarize(header) == expected
