"""The tile size estimate of the map settings page (app/tiles/estimate.py) and the
area a default view shows (`view_bounds`, app/places/boundary.py)."""

import math
from pathlib import Path

import pytest

from app.places.boundary import VIEW_HEIGHT, VIEW_WIDTH, fit_view, view_bounds
from app.templating import STATIC_DIR
from app.tiles.estimate import (
    AVERAGE_CONTEXT_TILE_BYTES,
    AVERAGE_DETAIL_TILE_BYTES,
    CONTEXT_MARGIN_DEGREES,
    CONTEXT_MAX_ZOOM,
    estimate_bytes,
    polygon_boxes,
    tile_count,
)

# The box M1.025 cut Pontiac, Illinois from (tests/data/README.md).
PONTIAC = (-88.66, 40.85, -88.59, 40.91)


def test_pontiac_has_108_tiles_up_to_zoom_15() -> None:
    # 1 tile a zoom up to 7, 2 a zoom from 8 to 12, then 6, 20 and 64.
    assert tile_count([PONTIAC], 15) == 108
    assert tile_count([PONTIAC], 0) == 1


def test_each_area_is_counted_by_its_own_box() -> None:
    near = (-88.66, 40.85, -88.65, 40.86)
    far = (-88.60, 40.90, -88.59, 40.91)
    assert tile_count([near, far], 15) == tile_count([near], 15) + tile_count([far], 15)
    assert tile_count([near, far], 15) < tile_count([PONTIAC], 15)


def test_the_estimate_counts_the_region_once_and_adds_the_detailed_areas() -> None:
    west, south, east, north = PONTIAC
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    polygon = {"type": "Polygon", "coordinates": [ring]}
    context = 23 * AVERAGE_CONTEXT_TILE_BYTES
    detail = 96 * AVERAGE_DETAIL_TILE_BYTES
    assert estimate_bytes(polygon, 9) == (23, context)
    assert estimate_bytes(polygon, 15) == (119, context + detail)
    both = {"type": "MultiPolygon", "coordinates": [[ring], [ring]]}
    assert polygon_boxes(both) == [PONTIAC, PONTIAC]
    assert estimate_bytes(both, 15) == (215, context + 2 * detail)


def test_the_poles_and_the_date_line_stay_on_the_map() -> None:
    assert tile_count([(-180.0, -90.0, 180.0, 90.0)], 2) == 1 + 4 + 16


def test_the_page_script_uses_the_same_numbers() -> None:
    script = (Path(STATIC_DIR) / "js" / "map-settings.js").read_text(encoding="utf-8")
    assert f"const CONTEXT_MAX_ZOOM = {CONTEXT_MAX_ZOOM};" in script
    assert f"const CONTEXT_MARGIN_DEGREES = {CONTEXT_MARGIN_DEGREES};" in script
    assert f"const AVERAGE_CONTEXT_TILE_BYTES = {AVERAGE_CONTEXT_TILE_BYTES:_};" in script
    assert f"const AVERAGE_DETAIL_TILE_BYTES = {AVERAGE_DETAIL_TILE_BYTES:_};" in script


@pytest.mark.parametrize("zoom", [3, 11, 15])
def test_a_view_shows_what_it_was_fitted_to(zoom: int) -> None:
    centre, fitted = fit_view(PONTIAC)
    longitude, latitude = (float(n) for n in centre.desc[6:-1].split())
    west, south, east, north = view_bounds(longitude, latitude, fitted)
    assert west <= PONTIAC[0] and east >= PONTIAC[2]
    assert south <= PONTIAC[1] and north >= PONTIAC[3]
    # Any view's width in degrees follows from its pixels.
    west, _south, east, _north = view_bounds(-88.63, 40.88, zoom)
    assert math.isclose(east - west, VIEW_WIDTH / (512 * 2**zoom) * 360)
    assert VIEW_HEIGHT < VIEW_WIDTH


def test_a_view_past_the_edges_of_the_map_is_cut_to_them() -> None:
    west, _south, east, north = view_bounds(170, 84, 1)
    assert (east, north) == pytest.approx((180, 85.0511), abs=1e-3)
    assert west < 170
