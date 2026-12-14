"""Deny by default on the admin host, and the access rules (app/auth/authorization.py).

Anonymous requests need no database: without a session cookie there is nothing to
look up. Signed-in users over HTTP: tests/integration/test_access_rules.py.
"""

import uuid
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, FastAPI
from routesupport import admin_routes, anonymous_client, assert_requires_sign_in
from sqlalchemy import Select, select
from sqlalchemy.dialects import postgresql
from starlette.exceptions import HTTPException

from app.auth.authorization import (
    can_access_municipality,
    require_admin,
    require_municipality_access,
    scope_to_user,
)
from app.auth.public import PUBLIC
from app.hosts import SiteKind, site_route
from app.main import create_app
from app.models.user import User, UserRole

# The routes open on the admin host without signing in. Marking a route PUBLIC
# fails test_public_routes_are_the_allowlist until it is added here too.
PUBLIC_PATHS = {
    "/healthz",  # monitoring
    "/language",  # the language switcher, also on the sign-in page
    "/media/{key}",  # public files, public on every host
    "/media-private/{key}",  # a valid signature is the permission
    "/sign-in",
    "/sign-out",  # harmless without a session
}

HERE = uuid.UUID("00000000-0000-4000-8000-00000000000a")
ELSEWHERE = uuid.UUID("00000000-0000-4000-8000-00000000000b")


def test_public_routes_are_the_allowlist() -> None:
    public = {route.path_format for route in admin_routes(create_app()) if route.public}
    assert public == PUBLIC_PATHS


def test_every_other_admin_route_sends_anonymous_visitors_to_sign_in() -> None:
    app = create_app()
    protected = [route for route in admin_routes(app) if not route.public]
    assert {route.path_format for route in protected} >= {"/"}
    client = anonymous_client(app)
    for route in protected:
        assert_requires_sign_in(client, route)


def test_a_new_admin_route_is_protected_without_code_of_its_own() -> None:
    app = create_app()
    admin = APIRouter(route_class=site_route(SiteKind.ADMIN))

    @admin.get("/photos/{photo_id}")
    async def photo(photo_id: uuid.UUID) -> str:
        return "photo"

    @admin.post("/photos/{photo_id}/publish")
    async def publish(photo_id: uuid.UUID) -> str:
        return "published"

    app.include_router(admin)
    client = anonymous_client(app)
    new = [route for route in admin_routes(app) if route.path_format.startswith("/photos/")]
    assert {(route.method, route.public) for route in new} == {("GET", False), ("POST", False)}
    for route in new:
        assert_requires_sign_in(client, route)

    response = client.get(f"/photos/{HERE}?size=large")
    assert response.headers["location"] == f"/sign-in?next=%2Fphotos%2F{HERE}%3Fsize%3Dlarge"
    # A POST cannot be repeated after signing in, so it comes back to the dashboard.
    assert client.post(f"/photos/{HERE}/publish").headers["location"] == "/sign-in"


def test_a_route_for_every_host_is_protected_on_the_admin_host_only() -> None:
    app = create_app()
    everywhere = APIRouter()

    @everywhere.get("/about")
    async def about() -> str:
        return "about"

    app.include_router(everywhere)
    [route] = [route for route in admin_routes(app) if route.path_format == "/about"]
    assert_requires_sign_in(anonymous_client(app), route)
    town = anonymous_client(app)
    assert town.get("/about", headers={"Host": "pontiac.theold.town"}).json() == "about"


def test_a_public_route_answers_without_signing_in() -> None:
    app = create_app()
    admin = APIRouter(route_class=site_route(SiteKind.ADMIN))

    @admin.get("/open", dependencies=[PUBLIC])
    async def open_page() -> str:
        return "open"

    app.include_router(admin)
    assert anonymous_client(app).get("/open").json() == "open"
    assert {r.path_format for r in admin_routes(app) if r.public} == PUBLIC_PATHS | {"/open"}


def test_anything_but_a_fastapi_route_fails_the_check() -> None:
    app = create_app()

    async def raw(scope: object, receive: object, send: object) -> None:
        raise AssertionError("never called")

    app.mount("/raw", raw)
    with pytest.raises(AssertionError, match="not a FastAPI route"):
        admin_routes(app)


# --- The access rules ---------------------------------------------------------------


def make_user(
    role: UserRole, municipality_id: uuid.UUID | None = None, *, active: bool = True
) -> User:
    return User(
        id=uuid.uuid4(),
        email=f"{role}@example.org",
        display_name=str(role),
        role=role,
        municipality_id=municipality_id,
        is_active=active,
    )


ADMIN = make_user(UserRole.ADMIN)
REPRESENTATIVE = make_user(UserRole.REPRESENTATIVE, HERE)
DEACTIVATED = make_user(UserRole.REPRESENTATIVE, HERE, active=False)


@pytest.mark.parametrize(
    ("user", "here", "elsewhere"),
    [(ADMIN, True, True), (REPRESENTATIVE, True, False), (DEACTIVATED, False, False)],
)
def test_who_can_access_a_municipality(user: User, here: bool, elsewhere: bool) -> None:
    assert can_access_municipality(user, HERE) is here
    assert can_access_municipality(user, ELSEWHERE) is elsewhere


@pytest.mark.asyncio
async def test_require_municipality_access() -> None:
    assert await require_municipality_access(HERE, ADMIN) is ADMIN
    assert await require_municipality_access(ELSEWHERE, ADMIN) is ADMIN
    assert await require_municipality_access(HERE, REPRESENTATIVE) is REPRESENTATIVE
    with pytest.raises(HTTPException) as refused:
        await require_municipality_access(ELSEWHERE, REPRESENTATIVE)
    assert refused.value.status_code == 404


@pytest.mark.asyncio
async def test_require_admin() -> None:
    assert await require_admin(ADMIN) is ADMIN
    with pytest.raises(HTTPException) as refused:
        await require_admin(REPRESENTATIVE)
    assert refused.value.status_code == 404


def where_clause(statement: Select[tuple[User]]) -> str:
    compiled = statement.compile(
        dialect=postgresql.dialect(),  # type: ignore[no-untyped-call]
        compile_kwargs={"literal_binds": True},
    )
    text = str(compiled)
    return text.partition("WHERE")[2].strip()


def test_scope_to_user_builds_the_right_condition() -> None:
    query = select(User)
    assert where_clause(scope_to_user(query, ADMIN, User.municipality_id)) == "true"
    assert where_clause(scope_to_user(query, REPRESENTATIVE, User.municipality_id)) == (
        f"app_user.municipality_id = '{HERE}'"
    )
    assert where_clause(scope_to_user(query, DEACTIVATED, User.municipality_id)) == "false"
    no_municipality = make_user(UserRole.REPRESENTATIVE)
    assert where_clause(scope_to_user(query, no_municipality, User.municipality_id)) == "false"


def test_the_dependency_takes_the_municipality_from_the_path() -> None:
    """Used as a dependency, `municipality_id` comes from the route's path."""
    app = FastAPI()

    @app.get("/municipalities/{municipality_id}")
    async def page(user: Annotated[User, Depends(require_municipality_access)]) -> str:
        return str(user.role)

    route = app.routes[-1]
    dependant = route.dependant  # type: ignore[attr-defined]
    [access] = dependant.dependencies
    assert [param.name for param in access.path_params] == ["municipality_id"]
