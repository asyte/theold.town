"""A rough size of a municipality's tiles, shown on the map settings page before its
tile areas are saved (M1.026). The page's script (`app/static/js/map-settings.js`)
does the same sums as the admin draws, so keep the two in step.

Count the tiles in the regional context, then the detailed tiles touched by
each drawn area's bounding box. The detailed count can overestimate polygons
that leave parts of their box empty or share tiles. Average sizes are based on
cuts of downtown and all of Pontiac, Illinois (M1.027).
"""

import math
from collections.abc import Iterable
from typing import Any

CONTEXT_MAX_ZOOM = 9
CONTEXT_MARGIN_DEGREES = 0.5
AVERAGE_CONTEXT_TILE_BYTES = 55_000
AVERAGE_DETAIL_TILE_BYTES = 5_000
_MAX_LATITUDE = 85.0511


def _tile_x(longitude: float, zoom: int) -> int:
    count = 1 << zoom
    return min(count - 1, max(0, math.floor((longitude + 180) / 360 * count)))


def _tile_y(latitude: float, zoom: int) -> int:
    count = 1 << zoom
    latitude = max(min(latitude, _MAX_LATITUDE), -_MAX_LATITUDE)
    sin = math.sin(math.radians(latitude))
    y = 0.5 - math.log((1 + sin) / (1 - sin)) / (4 * math.pi)
    return min(count - 1, max(0, math.floor(y * count)))


def tile_count(
    boxes: Iterable[tuple[float, float, float, float]], max_zoom: int, *, min_zoom: int = 0
) -> int:
    """Tiles from `min_zoom` to `max_zoom` touched by each box (west, south, east,
    north), added up."""
    total = 0
    for west, south, east, north in boxes:
        for zoom in range(min_zoom, max_zoom + 1):
            columns = _tile_x(east, zoom) - _tile_x(west, zoom) + 1
            rows = _tile_y(south, zoom) - _tile_y(north, zoom) + 1
            total += columns * rows
    return total


def polygon_boxes(geometry: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    """The bounding box (west, south, east, north) of each polygon's outer ring in a
    GeoJSON Polygon or MultiPolygon."""
    polygons = (
        [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    )
    boxes = []
    for polygon in polygons:
        longitudes = [position[0] for position in polygon[0]]
        latitudes = [position[1] for position in polygon[0]]
        boxes.append((min(longitudes), min(latitudes), max(longitudes), max(latitudes)))
    return boxes


def context_bounds(
    boxes: list[tuple[float, float, float, float]],
) -> tuple[float, float, float, float]:
    """The bounding region shared by the estimate and the extraction job."""
    margin = CONTEXT_MARGIN_DEGREES
    return (
        max(-180, min(box[0] for box in boxes) - margin),
        max(-90, min(box[1] for box in boxes) - margin),
        min(180, max(box[2] for box in boxes) + margin),
        min(90, max(box[3] for box in boxes) + margin),
    )


def estimate_bytes(geometry: dict[str, Any], max_zoom: int) -> tuple[int, int]:
    """(tiles, bytes): approximate size of the finished municipality archive."""
    boxes = polygon_boxes(geometry)
    if not boxes:
        return 0, 0
    context = tile_count([context_bounds(boxes)], min(CONTEXT_MAX_ZOOM, max_zoom))
    detail = tile_count(boxes, max_zoom, min_zoom=CONTEXT_MAX_ZOOM + 1)
    return (
        context + detail,
        context * AVERAGE_CONTEXT_TILE_BYTES + detail * AVERAGE_DETAIL_TILE_BYTES,
    )
