"""Finding a municipality's place without the database (app/places/): reading the
Census Gazetteer, the outline lookups against mocked TIGERweb and Nominatim, and
the default view fitted to an outline."""

import json
import math
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.admin.municipalities import suggest_subdomain
from app.config import Settings, get_settings
from app.models.municipality import BoundarySource
from app.models.place import Place, PlaceLevel
from app.places import gazetteer, outlines
from app.places.boundary import fit_view, is_outline

GAZETTEER = Path(__file__).resolve().parent.parent / "data" / "gazetteer"

# A square around Pontiac, Michigan.
PONTIAC_OUTLINE = {
    "type": "Polygon",
    "coordinates": [
        [
            [-83.335, 42.604],
            [-83.248, 42.604],
            [-83.248, 42.700],
            [-83.335, 42.700],
            [-83.335, 42.604],
        ]
    ],
}


@pytest.fixture
def settings() -> Settings:
    return get_settings()


# --- The Gazetteer ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("full", "name", "kind"),
    [
        ("Pontiac city", "Pontiac", "city"),
        ("Lake in the Hills village", "Lake in the Hills", "village"),
        ("Bloomfield charter township", "Bloomfield", "charter township"),
        ("Coeur d'Alene city", "Coeur d'Alene", "city"),
        ("Pontiac CDP", "Pontiac", "CDP"),
        ("Indianapolis city (balance)", "Indianapolis", "city"),
        ("Carson City", "Carson City", ""),
        ("Aguada zona urbana", "Aguada", "zona urbana"),
    ],
)
def test_names_are_split_from_their_kind(full: str, name: str, kind: str) -> None:
    assert gazetteer.split_kind(full) == (name, kind)


def test_names_are_folded_for_searching() -> None:
    assert gazetteer.fold("Cañon City") == "canon city"
    assert gazetteer.fold("Utqiaġvik") == "utqiagvik"


def _rows() -> list[dict[str, Any]]:
    return gazetteer.parse(gazetteer.find_files(GAZETTEER))


def test_the_fixture_files_are_read() -> None:
    rows = {row["geoid"]: row for row in _rows()}
    places = {g for g, row in rows.items() if row["level"] is PlaceLevel.PLACE}
    subdivisions = set(rows) - places
    assert len(places) == 8
    # Kept: townships and towns. Left out: the CCD (statistical) and the
    # subdivisions that repeat a place (fictitious: Pontiac and Springfield cities).
    assert subdivisions == {"1710561028", "2612509110", "3801763580", "5002769550"}

    pontiac = rows["2665440"]
    assert (pontiac["name"], pontiac["kind"], pontiac["state"], pontiac["county"]) == (
        "Pontiac",
        "city",
        "MI",
        "",
    )
    assert pontiac["land_area"] == 51503077
    assert pontiac["location"].desc == "POINT(-83.287363 42.649228)"
    township = rows["1710561028"]
    assert (township["name"], township["kind"], township["county"]) == (
        "Pontiac",
        "township",
        "Livingston County",
    )
    canon = rows["0811810"]
    assert (canon["name"], canon["search_name"]) == ("Cañon City", "canon city")


def test_zipped_files_are_read_too(tmp_path: Path) -> None:
    for path in GAZETTEER.iterdir():
        with zipfile.ZipFile(tmp_path / path.with_suffix(".zip").name, "w") as archive:
            archive.write(path, path.name)
    paths = gazetteer.find_files(tmp_path)
    assert all(path.suffix == ".zip" for path in paths.values())
    assert len(gazetteer.parse(paths)) == len(_rows())


def test_newer_text_files_beat_older_zips(tmp_path: Path) -> None:
    for name in gazetteer.FILES:
        (tmp_path / f"2024_Gaz_{name}_national.zip").touch()
        (tmp_path / f"2025_Gaz_{name}_national.txt").touch()

    assert gazetteer.find_files(tmp_path) == {
        name: tmp_path / f"2025_Gaz_{name}_national.txt" for name in gazetteer.FILES
    }


def test_newest_complete_year_can_mix_formats(tmp_path: Path) -> None:
    expected = {
        "place": tmp_path / "2025_Gaz_place_national.zip",
        "cousubs": tmp_path / "2025_Gaz_cousubs_national.txt",
        "counties": tmp_path / "2025_Gaz_counties_national.zip",
    }
    for path in expected.values():
        path.touch()
    (tmp_path / "2025_Gaz_place_national.txt").touch()
    (tmp_path / "2026_Gaz_counties_national.zip").touch()
    (tmp_path / "2026_Gaz_cousubs_national.txt").mkdir()
    (tmp_path / "2026_Gaz_place_national.txt").touch()

    assert gazetteer.find_files(tmp_path) == expected


def test_files_from_different_years_cannot_complete_a_set(tmp_path: Path) -> None:
    (tmp_path / "2024_Gaz_place_national.zip").touch()
    (tmp_path / "2025_Gaz_counties_national.txt").touch()
    (tmp_path / "2025_Gaz_cousubs_national.zip").touch()
    with pytest.raises(gazetteer.GazetteerError, match="no complete Gazetteer year"):
        gazetteer.find_files(tmp_path)


def test_missing_or_broken_files_are_reported(tmp_path: Path) -> None:
    with pytest.raises(gazetteer.GazetteerError, match="place"):
        gazetteer.find_files(tmp_path)
    broken = tmp_path / "2025_Gaz_place_national.txt"
    header = gazetteer.read_lines(gazetteer.find_files(GAZETTEER)[gazetteer.PLACES])[0]
    broken.write_text(f"{header}\nMI|2665440\n", encoding="utf-8")
    with pytest.raises(gazetteer.GazetteerError, match="line 2"):
        gazetteer.parse_places(gazetteer.read_lines(broken))
    broken.write_bytes(b"CO|0811810|Ca\xc3")
    with pytest.raises(gazetteer.GazetteerError, match=r"could not read.*2025_Gaz_place"):
        gazetteer.read_lines(broken)


@pytest.mark.parametrize(
    ("file", "column", "source"),
    [
        (gazetteer.PLACES, "ANSICODE", "places"),
        (gazetteer.SUBDIVISIONS, "INTPTLONG", "county subdivisions"),
        (gazetteer.COUNTIES, "NAME", "counties"),
    ],
)
def test_required_columns_are_checked_before_reading_rows(
    tmp_path: Path, file: str, column: str, source: str
) -> None:
    paths = gazetteer.find_files(GAZETTEER)
    content = paths[file].read_text(encoding="utf-8")
    paths[file] = tmp_path / paths[file].name
    paths[file].write_text(content.replace(column, "OTHER", 1), encoding="utf-8")
    with pytest.raises(gazetteer.GazetteerError, match=rf"{source} file.*missing.*{column}"):
        gazetteer.parse(paths)


def test_subdivisions_must_include_a_municipality(tmp_path: Path) -> None:
    paths = gazetteer.find_files(GAZETTEER)
    lines = gazetteer.read_lines(paths[gazetteer.SUBDIVISIONS])
    path = tmp_path / paths[gazetteer.SUBDIVISIONS].name
    statistical = next(line for line in lines if "|S|" in line)
    path.write_text(f"{lines[0]}\n{statistical}\n", encoding="utf-8")
    paths[gazetteer.SUBDIVISIONS] = path
    with pytest.raises(gazetteer.GazetteerError, match="county subdivisions file holds no"):
        gazetteer.parse(paths)


@pytest.mark.parametrize("county", ["", "17105|   "])
def test_each_kept_subdivision_needs_a_county_name(county: str) -> None:
    counties = ["GEOID|NAME", "26125|Oakland County", county]
    lines = gazetteer.read_lines(gazetteer.find_files(GAZETTEER)[gazetteer.SUBDIVISIONS])
    with pytest.raises(gazetteer.GazetteerError, match="17105"):
        gazetteer.parse_subdivisions(lines, gazetteer.parse_counties(counties), set())


def test_blank_county_code_is_reported() -> None:
    with pytest.raises(gazetteer.GazetteerError, match="counties file, line 2: missing GEOID"):
        gazetteer.parse_counties(["GEOID|NAME", " |Livingston County"])


@pytest.mark.parametrize(
    ("file", "source", "geoid"),
    [
        (gazetteer.PLACES, "places", "0811810"),
        (gazetteer.SUBDIVISIONS, "county subdivisions", "1710561028"),
        (gazetteer.COUNTIES, "counties", "17105"),
    ],
)
@pytest.mark.parametrize("suffix", ["", "0000", "X", "\N{FULLWIDTH DIGIT ZERO}"])
def test_geoid_requires_the_correct_number_of_ascii_digits_for_each_file(
    tmp_path: Path, file: str, source: str, geoid: str, suffix: str
) -> None:
    paths = gazetteer.find_files(GAZETTEER)
    content = paths[file].read_text(encoding="utf-8")
    paths[file] = tmp_path / paths[file].name
    invalid = geoid[:-1] + suffix
    paths[file].write_text(content.replace(f"|{geoid}|", f"|{invalid}|", 1), encoding="utf-8")
    error = rf"{source} file, line 2: .*GEOID.*{len(geoid)} ASCII digits"
    with pytest.raises(gazetteer.GazetteerError, match=error):
        gazetteer.parse(paths)


def _mock(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_the_newest_published_year_is_found() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200 if "/2025_Gazetteer/" in request.url.path else 404)

    async with _mock(handler) as client:
        year = await gazetteer.newest_year(client, "https://census.test", date(2026, 3, 1))
    assert year == 2025
    assert asked == [
        "/2026_Gazetteer/2026_Gaz_place_national.zip",
        "/2025_Gazetteer/2025_Gaz_place_national.zip",
    ]


@pytest.mark.asyncio
async def test_downloading_fetches_the_three_files(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=request.url.path.encode())

    async with _mock(handler) as client:
        paths = await gazetteer.download(client, "https://census.test", 2025, tmp_path)
    assert set(paths) == set(gazetteer.FILES)
    assert paths["place"].read_text() == "/2025_Gazetteer/2025_Gaz_place_national.zip"


# --- Places -------------------------------------------------------------------------


def _place(**fields: Any) -> Place:
    base = {
        "geoid": "2665440",
        "level": PlaceLevel.PLACE,
        "name": "Pontiac",
        "kind": "city",
        "county": "",
        "state": "MI",
    }
    return Place(**(base | fields))


def test_place_labels() -> None:
    assert _place().label == "Pontiac, Michigan (city)"
    township = _place(
        geoid="1710561028",
        level=PlaceLevel.COUNTY_SUBDIVISION,
        kind="township",
        county="Livingston County",
        state="IL",
    )
    assert township.label == "Pontiac Township, Livingston County, Illinois"
    assert _place(name="Carson City", kind="", state="NV").label == "Carson City, Nevada"


@pytest.mark.parametrize(
    ("name", "subdomain"),
    [("Pontiac", "pontiac"), ("St. Louis", "st-louis"), ("Cañon City", "canon-city"), ("Ō", "")],
)
def test_a_subdomain_is_suggested_from_the_name(name: str, subdomain: str) -> None:
    assert suggest_subdomain(name) == subdomain


# --- Outlines -----------------------------------------------------------------------


def _feature_collection(*geometries: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": g, "properties": {}} for g in geometries],
    }


@pytest.mark.asyncio
async def test_tigerweb_finds_a_place_by_geoid(settings: Settings) -> None:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if request.url.path.endswith("/4/query"):
            return httpx.Response(200, json=_feature_collection(PONTIAC_OUTLINE))
        return httpx.Response(404)

    async with _mock(handler) as client:
        found = await outlines.tigerweb_outline(client, settings, "2665440")
    assert found == outlines.Outline(PONTIAC_OUTLINE, BoundarySource.TIGERWEB)
    assert asked[0].url.params["where"] == "GEOID='2665440'"
    assert asked[0].url.params["outSR"] == "4326"


@pytest.mark.asyncio
async def test_tigerweb_tries_cdps_and_reports_none(settings: Settings) -> None:
    layers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        layers.append(request.url.path.split("/")[-2])
        return httpx.Response(200, json=_feature_collection())

    async with _mock(handler) as client:
        assert await outlines.tigerweb_outline(client, settings, "2959060") is None
        assert await outlines.tigerweb_outline(client, settings, "1710561028") is None
    assert layers == ["4", "5", "1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        {"error": {"message": "Invalid SQL statement"}},
        [],
        {},
        {"features": 42},
        {"features": {}},
        {"features": [None]},
    ],
)
async def test_tigerweb_errors_are_lookup_failures(settings: Settings, data: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=data)

    async with _mock(handler) as client:
        with pytest.raises(outlines.LookupFailed):
            await outlines.tigerweb_outline(client, settings, "2665440")


@pytest.mark.asyncio
async def test_tigerweb_rejects_invalid_geoids_before_lookup(settings: Settings) -> None:
    async with _mock(lambda request: pytest.fail("Unexpected TIGERweb request")) as client:
        with pytest.raises(ValueError, match="GEOID"):
            await outlines.tigerweb_outline(client, settings, "26654' OR '1'='1")


NOMINATIM_PONTIAC = {
    "osm_type": "relation",
    "osm_id": 134564,
    "name": "Pontiac",
    "display_name": "Pontiac, Oakland County, Michigan, United States",
    "addresstype": "city",
    "address": {"city": "Pontiac", "state": "Michigan", "country_code": "us"},
}


def nominatim(geometry: dict[str, Any] | None = PONTIAC_OUTLINE) -> Callable[..., httpx.Response]:
    """A Nominatim that knows Pontiac, Michigan (with `geometry` as its outline)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return httpx.Response(200, json=[NOMINATIM_PONTIAC])
        if request.url.path == "/lookup" and request.url.params["osm_ids"] == "R134564":
            feature = {"type": "Feature", "properties": NOMINATIM_PONTIAC, "geometry": geometry}
            return httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})
        return httpx.Response(200, json=_feature_collection())

    return handler


@pytest.mark.asyncio
async def test_nominatim_search_and_lookup(settings: Settings) -> None:
    asked: list[httpx.Request] = []
    handler = nominatim()

    def recording(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return handler(request)

    async with _mock(recording) as client:
        found = await outlines.nominatim_search(client, settings, "Pontiac", "US", "en")
        looked_up = await outlines.nominatim_lookup(client, settings, "R134564")
        unknown = await outlines.nominatim_lookup(client, settings, "W1")
    expected = outlines.Found(
        osm_id="R134564",
        label="Pontiac, Oakland County, Michigan, United States",
        name="Pontiac",
        state_or_region="Michigan",
        country="US",
        kind="city",
    )
    assert found == [expected]
    assert looked_up == (expected, outlines.Outline(PONTIAC_OUTLINE, BoundarySource.NOMINATIM))
    assert unknown is None
    search = asked[0].url.params
    assert (search["q"], search["countrycodes"], search["accept-language"]) == (
        "Pontiac",
        "us",
        "en",
    )
    assert "polygon_geojson" not in search
    assert search["limit"] == str(outlines.SEARCH_LIMIT)
    assert asked[1].url.params["polygon_geojson"] == "1"


@pytest.mark.asyncio
@pytest.mark.parametrize("feature", [None, {}, {"properties": []}, {"properties": "invalid"}])
async def test_malformed_nominatim_feature_is_a_lookup_failure(
    settings: Settings, feature: object
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"features": [feature]})

    async with _mock(handler) as client:
        with pytest.raises(outlines.LookupFailed, match="Nominatim"):
            await outlines.nominatim_lookup(client, settings, "R134564")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["Point", [], {}])
async def test_a_place_without_a_polygon_has_no_outline(settings: Settings, kind: Any) -> None:
    async with _mock(nominatim({"type": kind, "coordinates": [-83.29, 42.64]})) as client:
        found = await outlines.nominatim_lookup(client, settings, "R134564")
    assert found is not None and found[1] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tiger_status", "tiger_data"),
    [(200, _feature_collection()), (503, {}), (200, {"features": 42})],
)
@pytest.mark.parametrize("geometry", [PONTIAC_OUTLINE, {"type": "Point"}, None])
async def test_census_fallback_uses_one_nominatim_request(
    settings: Settings,
    tiger_status: int,
    tiger_data: dict[str, Any],
    geometry: dict[str, Any] | None,
) -> None:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "/MapServer/" in request.url.path:
            return httpx.Response(tiger_status, json=tiger_data)
        asked.append(request)
        match = dict(NOMINATIM_PONTIAC)
        if geometry is not None:
            match["geojson"] = geometry
        return httpx.Response(200, json=[match])

    async with _mock(handler) as client:
        found = await outlines.place_outline(client, settings, _place(), "en")
    assert [request.url.path for request in asked] == ["/search"]
    params = asked[0].url.params
    assert params["q"] == "Pontiac, Michigan"
    assert params["countrycodes"] == "us"
    assert params["accept-language"] == "en"
    assert params["limit"] == "1"
    assert params["polygon_geojson"] == "1"
    assert float(params["polygon_threshold"]) == 0.00001
    if geometry == PONTIAC_OUTLINE:
        assert found == outlines.Outline(PONTIAC_OUTLINE, BoundarySource.NOMINATIM)
    else:
        assert found is None


@pytest.mark.asyncio
async def test_a_place_outline_fails_only_when_both_services_fail(settings: Settings) -> None:
    async with _mock(lambda request: httpx.Response(500)) as client:
        with pytest.raises(outlines.LookupFailed):
            await outlines.place_outline(client, settings, _place())

    def tigerweb_down(request: httpx.Request) -> httpx.Response:
        if "/MapServer/" in request.url.path:
            return httpx.Response(500)
        return httpx.Response(200, json=[])  # Nominatim: no such place

    async with _mock(tigerweb_down) as client:
        assert await outlines.place_outline(client, settings, _place()) is None


@pytest.mark.asyncio
async def test_the_lookup_client_says_who_it_is_and_nothing_more() -> None:
    async with outlines.client() as client:
        assert client.headers["User-Agent"] == "TheOldTown (+https://theold.town)"
        assert "Cookie" not in client.headers and "Referer" not in client.headers


# --- Cleaning and fitting -----------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        PONTIAC_OUTLINE,
        {"type": "MultiPolygon", "coordinates": [PONTIAC_OUTLINE["coordinates"]]},
    ],
)
def test_outlines_are_recognised(value: dict[str, Any]) -> None:
    assert is_outline(json.loads(json.dumps(value)))


@pytest.mark.parametrize(
    "value",
    [
        None,
        "Pontiac",
        {"type": [], "coordinates": []},
        {"type": {}, "coordinates": []},
        {"type": "Point", "coordinates": [0, 0]},
        {"type": "Polygon", "coordinates": []},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 0]]]},  # too few points
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [1, 0], ["x", 0]]]},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 91], [1, 0], [0, 0]]]},
    ],
)
def test_malformed_outlines_are_refused(value: Any) -> None:
    assert not is_outline(value)


def test_the_view_fits_the_outline() -> None:
    center, zoom = fit_view((-83.335, 42.604, -83.248, 42.700))
    lng, lat = (float(n) for n in center.desc.removeprefix("POINT(").rstrip(")").split())
    assert math.isclose(lng, -83.2915) and 42.604 < lat < 42.700
    # About 7 km by 11 km: zoom 11 shows ~ 20 km by 12 km in 800 x 500 pixels.
    assert zoom == 11
    assert fit_view((-180, -85, 180, 85))[1] == 0
    assert fit_view((-83.29, 42.64, -83.2899, 42.6401))[1] == 15
