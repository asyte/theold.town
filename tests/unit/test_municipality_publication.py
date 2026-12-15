"""Publication checks for incomplete drafts the database would reject."""

import pytest
from fastapi import Request
from geoalchemy2 import WKTElement

from app.admin.municipalities import publication_problems
from app.db import SRID
from app.models.municipality import Municipality, TilesStatus


@pytest.mark.parametrize(
    ("center", "zoom"), [(WKTElement("POINT(-88.63 40.88)", srid=SRID), None), (None, 0)]
)
def test_publish_requires_a_language_and_both_parts_of_the_view(
    center: WKTElement | None, zoom: int | None
) -> None:
    draft = Municipality(
        default_center=center,
        default_zoom=zoom,
        tiles_status=TilesStatus.READY,
        description="A town on Route 66.",
    )
    assert publication_problems(Request({"type": "http"}), draft) == {
        "view": "Set the default map view.",
        "languages": "Choose at least one language.",
    }
