"""`PUBLIC`: the mark on a route that answers on the admin host without signing in.

Every route on the admin host needs a signed-in user unless it carries this mark
(`app/auth/authorization.py`, `admin_guard`). Mark a single route or a whole router:

    @router.get("/sign-in", dependencies=[PUBLIC])
    router = APIRouter(dependencies=[PUBLIC])

Not on `include_router(..., dependencies=[PUBLIC])`: the guard reads the mark from
the route as declared, so a mark given there is ignored and the routes stay closed.

Only sign-in, sign-out, the language switcher, `/healthz`, stored files and (later)
account recovery are public. Each public route is also listed in the allowlist of
`tests/unit/test_authorization.py`, so making a route public needs both changes.
Static files (`/static`) are a mount, not a route, and are always public.

This module imports nothing from the app, so any router can use it.
"""

from fastapi import Depends
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute


async def public_route() -> None:
    """Does nothing: its presence among a route's dependencies is the mark."""


PUBLIC = Depends(public_route)


def is_public(route: BaseRoute | None) -> bool:
    """Whether `route` carries the `PUBLIC` mark, on itself or from its router."""
    if not isinstance(route, APIRoute):
        return False
    return any(dependency.call is public_route for dependency in route.dependant.dependencies)
