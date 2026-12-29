"""Shared labels and paths for the public sites."""

from urllib.parse import quote
from uuid import UUID

from app.i18n import N_


def photo_url(photo_id: UUID, slug: str | None) -> str:
    """The same permanent link in the map feed and public list."""
    return f"/photos/{photo_id}-{quote(slug or 'photo', safe='')}"


POLICIES = {
    "privacy": N_("Privacy policy"),
    "terms": N_("Terms of use"),
    "cookies": N_("Cookie notice"),
    "copyright": N_("Copyright and takedown policy"),
    "accessibility": N_("Accessibility statement"),
}
