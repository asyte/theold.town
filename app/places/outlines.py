"""Looking up a municipality's official outline, once, as the admin creates it.

- **US Census TIGERweb** (`TIGERWEB_URL`), by Census GEOID: places (incorporated
  places, then census-designated places) and county subdivisions (townships,
  towns). Public domain.
- **OpenStreetMap Nominatim** (`NOMINATIM_URL`): one search with polygon output for
  a US place TIGERweb has no outline for. Outside the US, one search when the
  admin presses "Search", then one lookup of the result picked. Nominatim's
  usage policy forbids autocomplete on its free server, so it never runs while
  typing. Outlines from it are OpenStreetMap data (ODbL).

Requests carry only the place's ID or the name typed, identify themselves as The
Old Town (`USER_AGENT`, no personal details), and never happen for visitors.

Failures (the service is down, slow, or answers nonsense) raise `LookupFailed`;
"no such place" or "no outline" is None, not an error. Outlines are GeoJSON
Polygons or MultiPolygons in longitude and latitude; `app/places/boundary.py` cleans
them before use.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.models.municipality import BoundarySource
from app.models.place import Place, PlaceLevel
from app.places.boundary import polygon_geometry

logger = logging.getLogger(__name__)

USER_AGENT = "TheOldTown (+https://theold.town)"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)

# TIGERweb's current layers (MapServer/{id}), by the GEOID's length.
TIGERWEB_LAYERS = {
    7: (4, 5),  # Incorporated Places, then Census Designated Places
    10: (1,),  # County Subdivisions
}
# Outline detail: coordinates to 6 decimals (10 cm) and simplified to about 1 m.
_TIGERWEB_PRECISION = 6
_SIMPLIFY_DEGREES = 0.00001
_POLYGON_PARAMS = {"polygon_geojson": "1", "polygon_threshold": str(_SIMPLIFY_DEGREES)}
SEARCH_LIMIT = 10

_GEOID = re.compile(r"[0-9]{7}|[0-9]{10}")
_OSM_ID = re.compile(r"([NWR])([0-9]{1,15})")


class LookupFailed(Exception):
    """A lookup service could not be used. The message says which and why."""


@dataclass(frozen=True)
class Outline:
    geometry: dict[str, Any]  # a GeoJSON Polygon or MultiPolygon
    source: BoundarySource


@dataclass(frozen=True)
class Found:
    """A place found by Nominatim: what the form is prefilled with."""

    osm_id: str  # "R134564": the OSM type's initial and its number
    label: str  # Nominatim's display name
    name: str
    state_or_region: str
    country: str  # ISO 3166-1 alpha-2, upper case; "" if Nominatim gave none
    kind: str  # Nominatim's address type: city, town, village...


def is_geoid(value: str) -> bool:
    return _GEOID.fullmatch(value) is not None


def is_osm_id(value: str) -> bool:
    return _OSM_ID.fullmatch(value) is not None


def client() -> httpx.AsyncClient:
    """An HTTP client for the lookups, identifying The Old Town. Close it after."""
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True
    )


async def _get_json(http: httpx.AsyncClient, service: str, url: str, params: dict[str, Any]) -> Any:
    try:
        response = await http.get(url, params=params)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("%s lookup failed: %s: %s", service, type(exc).__name__, exc)
        raise LookupFailed(f"{service}: {exc}") from exc


def _features(data: object, service: str) -> list[dict[str, Any]]:
    """An empty feature list means no match. A malformed one is a service failure."""
    if not isinstance(data, dict):
        raise LookupFailed(f"{service}: expected a GeoJSON object")
    if "error" in data:
        raise LookupFailed(f"{service}: {data['error']}")
    features = data.get("features")
    if not isinstance(features, list) or not all(isinstance(item, dict) for item in features):
        raise LookupFailed(f"{service}: expected a list of feature objects")
    return features


async def tigerweb_outline(
    http: httpx.AsyncClient, settings: Settings, geoid: str
) -> Outline | None:
    """The Census outline of the place or county subdivision `geoid`, or None if
    TIGERweb has none."""
    if not is_geoid(geoid):
        raise ValueError(f"{geoid!r} is not a Census GEOID")
    for layer in TIGERWEB_LAYERS[len(geoid)]:
        data = await _get_json(
            http,
            "TIGERweb",
            f"{settings.tigerweb_url}/{layer}/query",
            {
                "where": f"GEOID='{geoid}'",  # digits only, checked above
                "outFields": "GEOID",
                "returnGeometry": "true",
                "outSR": "4326",
                "geometryPrecision": str(_TIGERWEB_PRECISION),
                "maxAllowableOffset": str(_SIMPLIFY_DEGREES),
                "f": "geojson",
            },
        )
        for feature in _features(data, "TIGERweb"):
            geometry = polygon_geometry(feature.get("geometry"))
            if geometry is not None:
                return Outline(geometry, BoundarySource.TIGERWEB)
    return None


def _found(item: dict[str, Any]) -> Found | None:
    osm_type = str(item.get("osm_type", ""))[:1].upper()
    osm_id = f"{osm_type}{item.get('osm_id', '')}"
    if not is_osm_id(osm_id):
        return None
    address = item.get("address") or {}
    if not isinstance(address, dict):
        address = {}
    label = str(item.get("display_name") or item.get("name") or "")
    name = str(item.get("name") or label.split(",")[0]).strip()
    return Found(
        osm_id=osm_id,
        label=label,
        name=name,
        state_or_region=str(address.get("state") or address.get("region") or ""),
        country=str(address.get("country_code") or "").upper(),
        kind=str(item.get("addresstype") or item.get("type") or ""),
    )


def _common(language: str | None) -> dict[str, str]:
    params = {"addressdetails": "1"}
    if language:
        params["accept-language"] = language
    return params


async def _search(
    http: httpx.AsyncClient,
    settings: Settings,
    text: str,
    country: str | None,
    language: str | None,
    *,
    with_outline: bool = False,
) -> list[dict[str, Any]]:
    params = {
        **_common(language),
        "q": text,
        "format": "jsonv2",
        "layer": "address",
        "featureType": "settlement",
        "limit": "1" if with_outline else str(SEARCH_LIMIT),
    }
    if with_outline:
        params.update(_POLYGON_PARAMS)
    if country:
        params["countrycodes"] = country.lower()
    data = await _get_json(http, "Nominatim", f"{settings.nominatim_url}/search", params)
    if not isinstance(data, list):
        raise LookupFailed("Nominatim: the search did not answer with a list")
    return [item for item in data if isinstance(item, dict)]


async def nominatim_search(
    http: httpx.AsyncClient,
    settings: Settings,
    text: str,
    country: str | None,
    language: str | None = None,
) -> list[Found]:
    """Towns, cities and villages named `text` (in `country`, an ISO code, if
    given), best first. One request: call it only when the admin asks."""
    data = await _search(http, settings, text, country, language)
    found = [_found(item) for item in data]
    return [item for item in found if item is not None]


async def nominatim_lookup(
    http: httpx.AsyncClient, settings: Settings, osm_id: str, language: str | None = None
) -> tuple[Found, Outline | None] | None:
    """The place `osm_id` ("R134564") and its outline, if it has one (a town mapped
    as a single point has none). None if Nominatim does not know it."""
    if not is_osm_id(osm_id):
        raise ValueError(f"{osm_id!r} is not an OpenStreetMap ID")
    data = await _get_json(
        http,
        "Nominatim",
        f"{settings.nominatim_url}/lookup",
        {
            **_common(language),
            "osm_ids": osm_id,
            "format": "geojson",
            **_POLYGON_PARAMS,
        },
    )
    for feature in _features(data, "Nominatim"):
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            raise LookupFailed("Nominatim: expected a feature properties object")
        found = _found(properties)
        if found is not None:
            geometry = polygon_geometry(feature.get("geometry"))
            outline = Outline(geometry, BoundarySource.NOMINATIM) if geometry else None
            return found, outline
    return None


def nominatim_query(place: Place) -> str:
    """What to ask Nominatim for a Census place: "Pontiac, Michigan", or for a
    county subdivision "Pontiac Township, Livingston County, Illinois"."""
    if place.level is PlaceLevel.COUNTY_SUBDIVISION:
        return place.label
    return f"{place.name}, {place.state_name}"


async def place_outline(
    http: httpx.AsyncClient, settings: Settings, place: Place, language: str | None = None
) -> Outline | None:
    """The outline of a Census place: TIGERweb's, else Nominatim's best match in
    the US. None if neither has one. Raises `LookupFailed` only if both failed."""
    failures: list[LookupFailed] = []
    try:
        outline = await tigerweb_outline(http, settings, place.geoid)
        if outline is not None:
            return outline
    except LookupFailed as exc:
        failures.append(exc)
    try:
        # Request the best match's polygon here to avoid a second request to Nominatim.
        results = await _search(
            http, settings, nominatim_query(place), "US", language, with_outline=True
        )
        if results and _found(results[0]) is not None:
            geometry = polygon_geometry(results[0].get("geojson"))
            if geometry is not None:
                return Outline(geometry, BoundarySource.NOMINATIM)
    except LookupFailed as exc:
        failures.append(exc)
    if len(failures) == 2:
        raise LookupFailed("; ".join(str(failure) for failure in failures))
    return None
