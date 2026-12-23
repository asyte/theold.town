"""The admin navigation: a registry that each admin feature adds its own link to.

A feature registers its item where it defines its routes, so the link appears only
once the feature exists:

    navigation.register(NavItem("photos", N_("Photos"), "/photos", municipality=True))

The main links and those beside the municipality switcher each follow `ORDER`,
whatever order the modules are imported in. An item with `roles` is shown only
to users with one of those roles (the admin-only pages); hiding a link is no
protection, so its routes still need `require_admin` or the like.

`admin/base.html` renders the list from `nav_items(request)`, a template global. It
reads the role from `request.state.user_role`, a plain copy that stays readable on
error pages after a rollback has expired the user (`app/auth/sessions.py`).
"""

from collections.abc import Iterable
from dataclasses import dataclass

from fastapi import Request

from app.i18n import gettext
from app.models.user import UserRole

ORDER = (
    "dashboard",
    "municipalities",
    "photos",
    "flags",
    "policies",
    "activity",
    "account",
)
"""The keys of the panel's items, in the order they are shown."""


@dataclass(frozen=True)
class NavItem:
    key: str
    """One of `ORDER`."""
    label: str
    """Marked with `N_`; translated when shown."""
    path: str
    roles: frozenset[UserRole] | None = None
    """Shown only to these roles; None for every signed-in user."""
    municipality: bool = False
    """Show beside the municipality selection instead of in the main list."""

    def visible_to(self, role: UserRole | str | None) -> bool:
        if role is None:
            return False
        return self.roles is None or role in self.roles

    def is_current(self, path: str) -> bool:
        """Whether the page at `path` belongs to this item: its own page, or one
        below it (`/activity/<id>` is under Activity log). The dashboard (`/`)
        matches only itself."""
        if self.path == "/":
            return path == "/"
        return path == self.path or path.startswith(self.path.rstrip("/") + "/")


@dataclass(frozen=True)
class ShownItem:
    """An item as a template shows it."""

    label: str
    path: str
    current: bool


class Navigation:
    def __init__(self) -> None:
        self._items: dict[str, NavItem] = {}

    def register(self, item: NavItem) -> NavItem:
        """Add `item`. Its key must be one of `ORDER` and not taken yet."""
        if item.key not in ORDER:
            raise ValueError(f"unknown navigation item {item.key!r}; add it to ORDER")
        if item.key in self._items and self._items[item.key] != item:
            raise ValueError(f"navigation item {item.key!r} is already registered")
        self._items[item.key] = item
        return item

    def items(self) -> list[NavItem]:
        """Every registered item, in `ORDER`."""
        return sorted(self._items.values(), key=lambda item: ORDER.index(item.key))

    def visible(self, role: UserRole | str | None) -> Iterable[NavItem]:
        return (item for item in self.items() if item.visible_to(role))


navigation = Navigation()
"""The admin panel's navigation. Features register their items here."""

ADMIN_ONLY = frozenset({UserRole.ADMIN})


def nav_items(
    request: Request, registry: Navigation | None = None, *, municipality: bool = False
) -> list[ShownItem]:
    """Visible links for the main or municipality navigation, with the current page marked."""
    registry = registry or navigation
    if getattr(request.state, "user", None) is None:
        return []
    _ = gettext(request)
    role = getattr(request.state, "user_role", None)
    selected = getattr(request.state, "municipality_choice", None)
    path = request.url.path
    return [
        ShownItem(label=_(item.label), path=item.path, current=item.is_current(path))
        for item in registry.visible(role)
        if item.municipality == municipality and (item.key != "municipalities" or selected is None)
    ]
