"""A rough size of a municipality's tiles, shown on the map settings page before its
tile areas are saved (M1.026). The page's script (`app/static/js/map-settings.js`)
does the same sums as the admin draws, so keep the two in step.

The count is every tile, at each zoom from 0 to the most detailed, that the
bounding box of each drawn area touches: more than `pmtiles extract` cuts for a
shape that does not fill its box, and areas that share a tile count it twice. The
size is that count times `AVERAGE_TILE_BYTES`, measured on Pontiac, Illinois: its
108 tiles at zoom 0 to 15 came to about 1 MB (M1.025).
"""

import math
from collections.abc import Iterable
from typing import Any

AVERAGE_TILE_BYTES = 10_000
"""Bytes in an average tile, over all zooms (low zooms hold more, town tiles less)."""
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


def tile_count(boxes: Iterable[tuple[float, float, float, float]], max_zoom: int) -> int:
    """Tiles from zoom 0 to `max_zoom` touched by each box (west, south, east,
    north), added up."""
    total = 0
    for west, south, east, north in boxes:
        for zoom in range(max_zoom + 1):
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


def estimate_bytes(geometry: dict[str, Any], max_zoom: int) -> tuple[int, int]:
    """(tiles, bytes): about how many tiles, and how many bytes, the areas of
    `geometry` (a GeoJSON Polygon or MultiPolygon) make up to `max_zoom`."""
    tiles = tile_count(polygon_boxes(geometry), max_zoom)
    return tiles, tiles * AVERAGE_TILE_BYTES
