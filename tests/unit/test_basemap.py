"""The basemap (app/tiles/basemap.py): finding the newest build, cutting areas with
the `pmtiles` program from a small local archive, and the overview map in local
storage. Also the map style's URLs and files (app/static/map/).

The tests that run `pmtiles` need it installed (`python scripts/install-pmtiles.py`).
Without it they are skipped, except in CI (when `CI` is set), where they fail.
"""

import asyncio
import json
import subprocess
from contextlib import nullcontext
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from typer.testing import CliRunner

from app import cli
from app.config import Settings, get_settings
from app.security_headers import CONTENT_SECURITY_POLICY, map_page_headers
from app.storage import get_storage
from app.storage.keys import SITE_NAMESPACE
from app.templating import STATIC_DIR
from app.tiles import basemap
from app.tiles.basemap import (
    BasemapError,
    BBox,
    Overview,
    build_url,
    current_overview,
    extract,
    latest_build,
    refresh_overview,
    verify,
)

FIXTURE = Path(__file__).resolve().parent.parent / "data" / "basemap-pontiac.pmtiles"
MAP_DIR = Path(STATIC_DIR) / "map"
BUILDS = "https://build.example.org"
# Downtown Pontiac, inside the fixture's area.
DOWNTOWN = BBox(-88.64, 40.87, -88.62, 40.89)


@pytest.fixture
def settings() -> Settings:
    return get_settings()


# Finding the newest build


def builds_server(published: set[str], status_for_missing: int = 404) -> httpx.AsyncClient:
    """A client whose server has the builds named in `published` (`20261215`)."""
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        assert request.method == "HEAD"
        name = request.url.path.removeprefix("/").removesuffix(".pmtiles")
        return httpx.Response(200 if name in published else status_for_missing)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    client.asked = asked  # type: ignore[attr-defined]
    return client


@pytest.mark.asyncio
async def test_the_newest_build_is_todays() -> None:
    async with builds_server({"20261215", "20261214"}) as client:
        build = await latest_build(client, BUILDS, today=date(2026, 12, 15))
    assert build == basemap.Build(date(2026, 12, 15), f"{BUILDS}/20261215.pmtiles")


@pytest.mark.asyncio
async def test_an_earlier_day_is_used_when_the_newest_is_missing() -> None:
    async with builds_server({"20261212"}) as client:
        build = await latest_build(client, BUILDS + "/", today=date(2026, 12, 15))
        assert client.asked == [  # type: ignore[attr-defined]
            "/20261215.pmtiles",
            "/20261214.pmtiles",
            "/20261213.pmtiles",
            "/20261212.pmtiles",
        ]
    assert build.day == date(2026, 12, 12)


@pytest.mark.asyncio
async def test_forbidden_counts_as_missing() -> None:
    async with builds_server({"20261214"}, status_for_missing=403) as client:
        build = await latest_build(client, BUILDS, today=date(2026, 12, 15))
    assert build.day == date(2026, 12, 14)


@pytest.mark.asyncio
async def test_no_build_in_the_lookback_is_an_error() -> None:
    async with builds_server(set()) as client:
        with pytest.raises(BasemapError, match="in the last 3 days"):
            await latest_build(client, BUILDS, today=date(2026, 12, 15), lookback=3)
        assert len(client.asked) == 3  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_a_server_error_stops_the_search() -> None:
    async with builds_server(set(), status_for_missing=500) as client:
        with pytest.raises(BasemapError, match="answered 500"):
            await latest_build(client, BUILDS, today=date(2026, 12, 15))


@pytest.mark.asyncio
async def test_an_unreachable_server_is_an_error() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(BasemapError, match="cannot reach"):
            await latest_build(client, BUILDS, today=date(2026, 12, 15))


def test_build_urls_are_by_day() -> None:
    assert build_url(BUILDS, date(2027, 1, 2)) == f"{BUILDS}/20270102.pmtiles"


@pytest.mark.parametrize(
    "edges",
    [(10, 0, 5, 1), (0, 10, 1, 5), (-181, 0, 0, 1), (0, -91, 1, 0), (0, 0, 0, 1)],
)
def test_bad_bounding_boxes_are_refused(edges: tuple[float, float, float, float]) -> None:
    with pytest.raises(ValueError, match="not a bounding box"):
        BBox(*edges)


# Cutting areas


def test_an_area_is_cut_by_bounding_box(pmtiles: str, settings: Settings, tmp_path: Path) -> None:
    output = tmp_path / "downtown.pmtiles"
    output.write_bytes(FIXTURE.read_bytes())
    extract(str(FIXTURE), output, settings, max_zoom=12, bbox=DOWNTOWN)
    assert output.read_bytes()[:8] == b"PMTiles\x03"
    assert 0 < output.stat().st_size < FIXTURE.stat().st_size
    verify(output, settings)
    assert list(tmp_path.iterdir()) == [output]


def test_an_area_is_cut_by_polygon(pmtiles: str, settings: Settings, tmp_path: Path) -> None:
    west, south, east, north = -88.64, 40.87, -88.62, 40.89
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    feature = {
        "type": "Feature",
        "properties": {},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }
    output = tmp_path / "downtown.pmtiles"
    extract(str(FIXTURE), output, settings, max_zoom=10, min_zoom=2, region=feature)
    verify(output, settings)


def test_a_failed_extraction_leaves_no_file(
    pmtiles: str, settings: Settings, tmp_path: Path
) -> None:
    output = tmp_path / "out.pmtiles"
    with pytest.raises(BasemapError, match="pmtiles extract failed"):
        extract(str(tmp_path / "missing.pmtiles"), output, settings, max_zoom=5)
    assert not output.exists()


def test_a_missing_source_preserves_the_previous_archive(
    pmtiles: str, settings: Settings, tmp_path: Path
) -> None:
    output = tmp_path / "existing.pmtiles"
    original = FIXTURE.read_bytes()
    output.write_bytes(original)
    with pytest.raises(BasemapError, match="pmtiles extract failed"):
        extract(str(tmp_path / "missing.pmtiles"), output, settings, max_zoom=5, bbox=DOWNTOWN)
    assert output.read_bytes() == original
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize(
    ("times_out", "message"), [(True, "took longer"), (False, "not a PMTiles version 3 file")]
)
def test_an_incomplete_extract_preserves_the_previous_archive(
    times_out: bool,
    message: str,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def partial_extract(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        Path(command[3]).write_bytes(b"partial")
        if times_out:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", partial_extract)
    output = tmp_path / "existing.pmtiles"
    original = FIXTURE.read_bytes()
    output.write_bytes(original)
    with pytest.raises(BasemapError, match=message):
        extract(str(FIXTURE), output, settings, max_zoom=5, bbox=DOWNTOWN)
    assert output.read_bytes() == original
    assert list(tmp_path.iterdir()) == [output]


def test_a_failed_replacement_cleans_up_the_extract(
    pmtiles: str, settings: Settings, tmp_path: Path
) -> None:
    output = tmp_path / "directory"
    output.mkdir()
    with pytest.raises(BasemapError, match="cannot replace"):
        extract(str(FIXTURE), output, settings, max_zoom=5, bbox=DOWNTOWN)
    assert output.is_dir()
    assert list(tmp_path.iterdir()) == [output]


def test_a_file_that_is_not_pmtiles_fails_verification(settings: Settings, tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.pmtiles"
    bogus.write_bytes(b"<html>not found</html>")
    with pytest.raises(BasemapError, match="not a PMTiles version 3 file"):
        verify(bogus, settings)


def test_a_missing_program_is_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PMTILES_BIN", str(tmp_path / "no-such-pmtiles"))
    get_settings.cache_clear()
    with pytest.raises(BasemapError, match=r"install-pmtiles\.py"):
        extract(str(FIXTURE), tmp_path / "out.pmtiles", get_settings(), max_zoom=5)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"max_zoom": 16}, "bad zoom levels"),
        ({"max_zoom": 5, "min_zoom": 6}, "bad zoom levels"),
        ({"max_zoom": 5, "bbox": DOWNTOWN, "region": {"type": "Polygon"}}, "not both"),
        ({"max_zoom": 5, "region": {"type": "Point", "coordinates": [0, 0]}}, "Polygon"),
    ],
)
def test_bad_extraction_requests_are_refused(
    arguments: dict[str, Any], message: str, settings: Settings, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match=message):
        extract(str(FIXTURE), tmp_path / "out.pmtiles", settings, **arguments)


# The overview map


@pytest.fixture
def single_publisher(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real PostgreSQL lock is exercised in test_overview_refresh."""
    monkeypatch.setattr(basemap, "_overview_lock", lambda settings: nullcontext())


@pytest.mark.asyncio
async def test_the_overview_map_is_stored_and_replaced(
    pmtiles: str, settings: Settings, single_publisher: None
) -> None:
    storage = get_storage(settings)
    site = storage.namespace(SITE_NAMESPACE)
    assert await current_overview(storage) is None

    first = await refresh_overview(
        storage, settings, source=str(FIXTURE), build_day=date(2026, 12, 14), max_zoom=4
    )
    assert first.path.startswith("tiles/overview-") and first.path.endswith(".pmtiles")
    assert (first.build_day, first.max_zoom, first.previous) == (date(2026, 12, 14), 4, None)
    assert await current_overview(storage) == first
    stored = await site.head(first.path)
    assert stored.content_type == "application/vnd.pmtiles"
    assert storage.public_url(site.key(first.path)) == f"/media/_site/{first.path}"

    # The same content keeps its name.
    again = await refresh_overview(storage, settings, source=str(FIXTURE), max_zoom=4)
    assert (again.path, again.previous) == (first.path, None)

    # New content gets a new name; the file before it is kept for open pages...
    second = await refresh_overview(storage, settings, source=str(FIXTURE), max_zoom=5)
    assert second.path != first.path and second.previous == first.path
    assert await site.exists(first.path)

    # ...until the refresh after that.
    third = await refresh_overview(storage, settings, source=str(FIXTURE), max_zoom=6)
    assert third.previous == second.path
    assert not await site.exists(first.path)
    assert await site.exists(second.path) and await site.exists(third.path)


async def publish_with_busy_archive(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> tuple[Overview, Overview, Overview]:
    """Publish A, B and C, leaving A locked when C replaces B."""
    storage = get_storage(settings)
    site = storage.namespace(SITE_NAMESPACE)

    def fake_extract(source: str, output: Path, _settings: Settings, *, max_zoom: int) -> None:
        output.write_bytes(source.encode())

    monkeypatch.setattr(basemap, "extract", fake_extract)
    first = await refresh_overview(storage, settings, source="A")
    second = await refresh_overview(storage, settings, source="B")
    delete = storage.delete

    async def busy(key: str) -> None:
        if key == site.key(first.path):
            raise PermissionError("busy archive")
        await delete(key)

    monkeypatch.setattr(storage, "delete", busy)
    with pytest.raises(PermissionError, match="busy archive"):
        await refresh_overview(storage, settings, source="C")
    third = await current_overview(storage)
    assert third is not None and third.previous == second.path
    assert await site.get(third.path) == b"C"
    assert third.pending_deletions == (first.path,)
    return first, second, third


@pytest.mark.asyncio
async def test_retrying_the_same_overview_removes_the_expired_archive(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, single_publisher: None
) -> None:
    storage = get_storage(settings)
    site = storage.namespace(SITE_NAMESPACE)
    delete = storage.delete
    first, second, third = await publish_with_busy_archive(settings, monkeypatch)
    monkeypatch.setattr(storage, "delete", delete)

    retry = await refresh_overview(storage, settings, source="C")
    assert (retry.path, retry.previous) == (third.path, second.path)
    assert not await site.exists(first.path)
    assert await site.exists(second.path)
    assert retry.pending_deletions == ()
    assert await current_overview(storage) == retry

    fourth = await refresh_overview(storage, settings, source="D")
    assert not await site.exists(second.path)
    assert await site.exists(third.path) and await site.exists(fourth.path)


@pytest.mark.asyncio
async def test_a_busy_archive_does_not_block_other_deletions_and_can_be_reused(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, single_publisher: None
) -> None:
    storage = get_storage(settings)
    site = storage.namespace(SITE_NAMESPACE)
    first, second, third = await publish_with_busy_archive(settings, monkeypatch)
    with pytest.raises(PermissionError, match="busy archive"):
        await refresh_overview(storage, settings, source="D")
    fourth = await current_overview(storage)
    assert fourth is not None and fourth.previous == third.path
    assert fourth.pending_deletions == (first.path,)
    assert not await site.exists(second.path)

    reused = await refresh_overview(storage, settings, source="A")
    assert (reused.path, reused.previous) == (first.path, fourth.path)
    assert reused.pending_deletions == ()
    assert await site.get(first.path) == b"A"
    assert await site.get(fourth.path) == b"D"
    assert not await site.exists(third.path)


@pytest.mark.asyncio
async def test_the_overview_comes_from_the_newest_build(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, single_publisher: None
) -> None:
    async def newest(_client: httpx.AsyncClient, builds_url: str) -> basemap.Build:
        assert builds_url == "https://build.protomaps.com"
        return basemap.Build(date(2026, 12, 15), "https://build.protomaps.com/20261215.pmtiles")

    cut: list[tuple[str, int]] = []

    def fake_extract(source: str, output: Path, _settings: Settings, *, max_zoom: int) -> None:
        cut.append((source, max_zoom))
        output.write_bytes(FIXTURE.read_bytes())

    monkeypatch.setattr(basemap, "latest_build", newest)
    monkeypatch.setattr(basemap, "extract", fake_extract)
    overview = await refresh_overview(get_storage(settings), settings)
    assert cut == [("https://build.protomaps.com/20261215.pmtiles", 6)]
    assert overview.build_day == date(2026, 12, 15)


@pytest.mark.parametrize(
    ("source", "day"),
    [
        (f"{BUILDS}/20240229.pmtiles?download=1#map", date(2024, 2, 29)),
        (f"{BUILDS}/20251215.pmtiles/local.pmtiles?name=20251215.pmtiles", None),
        ("backup-20251215.pmtiles", None),
    ],
)
def test_only_the_archive_name_supplies_a_build_date(source: str, day: date | None) -> None:
    assert basemap._source_build_day(source) == day


def test_the_overview_record_round_trips() -> None:
    overview = Overview("tiles/overview-a.pmtiles", date(2026, 12, 15), 6, datetime.now(UTC), "x")
    assert Overview.from_json(overview.to_json()) == overview
    legacy = json.loads(overview.to_json())
    del legacy["pending_deletions"]
    assert Overview.from_json(json.dumps(legacy).encode()) == overview


# The command line


def test_the_cli_cuts_an_area(pmtiles: str, tmp_path: Path) -> None:
    output = tmp_path / "pontiac.pmtiles"
    result = CliRunner().invoke(
        cli.cli,
        [
            "basemap",
            "extract",
            str(output),
            "--bbox",
            "-88.64,40.87,-88.62,40.89",
            "--max-zoom",
            "12",
            "--source",
            str(FIXTURE),
        ],
    )
    assert result.exit_code == 0, result.output
    assert f"Wrote {output}" in result.output
    assert output.exists()


@pytest.mark.parametrize("feature", [False, True])
def test_the_cli_cuts_by_region(pmtiles: str, tmp_path: Path, feature: bool) -> None:
    region = tmp_path / "region.geojson"
    ring = [[-88.64, 40.87], [-88.62, 40.87], [-88.62, 40.89], [-88.64, 40.87]]
    shape = (
        {"type": "Feature", "geometry": {"type": "MultiPolygon", "coordinates": [[ring]]}}
        if feature
        else {"type": "Polygon", "coordinates": [ring]}
    )
    region.write_text(json.dumps(shape), encoding="utf-8")
    output = tmp_path / "pontiac.pmtiles"
    result = CliRunner().invoke(
        cli.cli,
        [
            "basemap",
            "extract",
            str(output),
            "--region",
            str(region),
            "--max-zoom",
            "8",
            "--source",
            str(FIXTURE),
        ],
    )
    assert result.exit_code == 0, result.output
    assert output.read_bytes().startswith(b"PMTiles")


@pytest.mark.parametrize(
    "contents",
    [
        "null",
        "[]",
        "{",
        '{"type":"Feature"}',
        '{"type":"Feature","geometry":null}',
        '{"type":"Point","coordinates":[0,0]}',
        '{"type":"Polygon"}',
        '{"type":"MultiPolygon","coordinates":[[]]}',
        '{"type":"Polygon","coordinates":[[[0,0],[true,0],[0,1],[0,0]]]}',
        '{"type":"Polygon","coordinates":[[[0,0],[1,0],[0,1],[1,1]]]}',
        '{"type":"Polygon","coordinates":[[[0,0],[1,1],[2,2],[0,0]]]}',
    ],
)
def test_the_cli_rejects_bad_regions_before_source_lookup(
    contents: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    region = tmp_path / "region.geojson"
    region.write_text(contents, encoding="utf-8")
    output = tmp_path / "out.pmtiles"
    lookup, cut = AsyncMock(), Mock()
    monkeypatch.setattr(cli, "configured_build", lookup)
    monkeypatch.setattr(cli, "extract", cut)

    result = CliRunner().invoke(
        cli.cli, ["basemap", "extract", str(output), "--region", str(region)]
    )

    lookup.assert_not_called()
    cut.assert_not_called()
    assert result.exit_code == 1
    assert "--region" in result.output
    assert not output.exists()


@pytest.mark.parametrize(
    "area", [[], ["--bbox", "1,2,3,4", "--region", "x.geojson"], ["--bbox", "1,2,3"]]
)
def test_the_cli_needs_one_good_area(area: list[str], tmp_path: Path) -> None:
    result = CliRunner().invoke(
        cli.cli, ["basemap", "extract", str(tmp_path / "out.pmtiles"), *area]
    )
    assert result.exit_code != 0


@pytest.mark.parametrize(
    ("filename", "day"),
    [("20251215.pmtiles", "2025-12-15"), ("local.pmtiles", None), ("20250229.pmtiles", None)],
)
def test_the_cli_makes_the_overview(
    pmtiles: str,
    tmp_path: Path,
    settings: Settings,
    filename: str,
    day: str | None,
    single_publisher: None,
) -> None:
    source = tmp_path / filename
    source.write_bytes(FIXTURE.read_bytes())
    before = datetime.now(UTC)
    result = CliRunner().invoke(cli.cli, ["basemap", "overview", "--source", str(source)])
    assert result.exit_code == 0, result.output
    assert "The overview map is now tiles/overview-" in result.output
    site = get_storage(settings).namespace(SITE_NAMESPACE)
    manifest = json.loads(asyncio.run(site.get(basemap.OVERVIEW_MANIFEST)))
    assert manifest["build_day"] == day
    assert before <= datetime.fromisoformat(manifest["made_at"]) <= datetime.now(UTC)
    assert f"build date {day or 'unknown'}" in result.output


@pytest.mark.parametrize("name", ["world.pmtiles", "20250229.pmtiles", "20251215.pmtiles"])
def test_configured_build_requires_an_absolute_path_and_a_valid_date(
    name: str, tmp_path: Path, settings: Settings
) -> None:
    path = tmp_path / name
    path.touch()
    settings.basemap_local_file = Path(name) if name == "20251215.pmtiles" else path
    with pytest.raises(BasemapError, match="absolute path to YYYYMMDD"):
        asyncio.run(basemap.configured_build(settings))


def test_basemap_commands_share_the_local_build_unless_overridden(
    pmtiles: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, single_publisher: None
) -> None:
    source = tmp_path / "20251215.pmtiles"
    source.write_bytes(FIXTURE.read_bytes())
    monkeypatch.setenv("BASEMAP_LOCAL_FILE", str(source))
    get_settings.cache_clear()
    lookup = AsyncMock(side_effect=AssertionError("unexpected online lookup"))
    monkeypatch.setattr(basemap, "latest_build", lookup)
    runner = CliRunner()
    overview = runner.invoke(cli.cli, ["basemap", "overview"])
    assert overview.exit_code == 0, overview.output
    assert "build date 2025-12-15" in overview.output
    area = runner.invoke(
        cli.cli, ["basemap", "extract", "out.pmtiles", "--bbox", DOWNTOWN.as_argument()]
    )
    assert area.exit_code == 0, area.output
    assert str(source) in area.output
    override = runner.invoke(cli.cli, ["basemap", "overview", "--source", str(FIXTURE)])
    assert override.exit_code == 0, override.output
    assert "build date unknown" in override.output
    lookup.assert_not_called()


def test_the_cli_reports_a_failed_overview(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        cli.cli, ["basemap", "overview", "--source", str(tmp_path / "missing.pmtiles")]
    )
    assert result.exit_code == 1
    assert "No new overview map" in result.output


# The style


def style() -> dict[str, Any]:
    found: dict[str, Any] = json.loads((MAP_DIR / "style.json").read_text(encoding="utf-8"))
    return found


def urls_in(value: Any, key: str = "") -> list[str]:
    """Every string in the style that a browser would request, but the attribution
    (links, not requests)."""
    if isinstance(value, dict):
        return [url for name, item in value.items() for url in urls_in(item, name)]
    if isinstance(value, list):
        return [url for item in value for url in urls_in(item, key)]
    if (
        isinstance(value, str)
        and key != "attribution"
        and ("://" in value or value.startswith("/"))
    ):
        return [value]
    return []


def test_the_style_requests_nothing_from_elsewhere() -> None:
    found = style()
    urls = urls_in(found)
    assert found["glyphs"] in urls and found["sprite"] in urls
    for url in urls:
        # Same origin (the page puts its own origin in front), or the tiles'
        # placeholder, which the page replaces with the storage or CDN URL.
        assert url.startswith("/static/map/") or url == "pmtiles://set-by-the-page", url
    assert [source["url"] for source in found["sources"].values()] == ["pmtiles://set-by-the-page"]


def test_the_style_credits_openstreetmap() -> None:
    for source in style()["sources"].values():
        assert "OpenStreetMap" in source["attribution"]


def test_every_font_and_sprite_the_style_uses_is_here() -> None:
    found = style()
    fonts: set[str] = set()

    def collect(value: Any) -> None:
        if isinstance(value, list):
            if value and value[0] == "literal" and isinstance(value[1], list):
                fonts.update(value[1])
            for item in value:
                collect(item)

    for layer in found["layers"]:
        text_font = layer.get("layout", {}).get("text-font")
        if text_font is not None:
            if all(isinstance(name, str) for name in text_font):
                fonts.update(text_font)
            else:
                collect(text_font)
    assert fonts == {"Noto Sans Regular", "Noto Sans Medium", "Noto Sans Italic"}
    for font in fonts:
        glyphs = MAP_DIR / "fonts" / font
        assert (glyphs / "0-255.pbf").is_file(), font
        assert len(list(glyphs.glob("*.pbf"))) == 256, font
    sprite = MAP_DIR / found["sprite"].removeprefix("/static/map/")
    for suffix in (".json", ".png", "@2x.json", "@2x.png"):
        assert sprite.with_name(sprite.name + suffix).is_file(), suffix


def test_points_of_interest_are_left_off() -> None:
    ids = {layer["id"] for layer in style()["layers"]}
    assert "pois" not in ids and "address_label" not in ids
    assert {"earth", "water", "roads_major", "places_locality"} <= ids


def test_licenses_ship_with_the_map_files() -> None:
    vendor = Path(STATIC_DIR) / "vendor"
    for path in [
        *vendor.glob("maplibre-gl-*/LICENSE.txt"),
        *vendor.glob("pmtiles-*/LICENSE"),
        MAP_DIR / "LICENSE.md",
        MAP_DIR / "fonts" / "OFL.txt",
        MAP_DIR / "sprites" / "LICENSE.md",
    ]:
        assert path.is_file() and path.stat().st_size > 0, path
    assert len(list(vendor.glob("maplibre-gl-*/LICENSE.txt"))) == 1
    assert len(list(vendor.glob("pmtiles-*/LICENSE"))) == 1


# The map page's Content Security Policy


def directives(policy: str) -> dict[str, list[str]]:
    return {part.split()[0]: part.split()[1:] for part in policy.split("; ")}


def test_a_map_page_may_read_tiles_from_the_cdn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("CDN_BASE_URL", "https://media.theold.town/tiles-root")
    get_settings.cache_clear()
    policy = directives(map_page_headers(get_settings())["Content-Security-Policy"])
    assert policy["connect-src"] == ["'self'", "https://media.theold.town"]
    assert policy["img-src"] == ["'self'", "data:", "blob:", "https://media.theold.town"]
    assert policy["script-src"] == ["'self'"]


def test_without_a_cdn_a_map_page_reads_only_this_site(settings: Settings) -> None:
    policy = directives(map_page_headers(settings)["Content-Security-Policy"])
    assert policy["connect-src"] == ["'self'"]
    # Other pages keep the strict policy.
    assert directives(CONTENT_SECURITY_POLICY)["img-src"] == ["'self'", "data:"]


# The quarterly job


def test_the_job_refreshes_the_overview(eager_jobs: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.jobs import celeryconfig
    from app.tiles import jobs

    made: list[str] = []

    async def refresh(_storage: object, settings: Settings) -> Overview:
        made.append(settings.basemap_builds_url)
        return Overview("tiles/overview-new.pmtiles", date(2026, 12, 15), 6, datetime.now(UTC))

    monkeypatch.setattr(jobs, "refresh_overview", refresh)
    assert jobs.refresh_overview_map.apply().get() == "tiles/overview-new.pmtiles"
    assert made == ["https://build.protomaps.com"]
    schedule = celeryconfig.beat_schedule["refresh-overview-map"]
    assert schedule["task"] == jobs.refresh_overview_map.name
