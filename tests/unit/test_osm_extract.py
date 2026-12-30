"""Regional OpenStreetMap downloads, with no external requests."""

import hashlib
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path

import httpx
import pytest
from celery.schedules import crontab
from typer.testing import CliRunner

from app.cli import cli
from app.config import ConfigError, get_settings
from app.geocoding import jobs, osm
from app.jobs import celery_app

URL = "https://maps.example.org/test-latest.osm.pbf"
DATED = "https://maps.example.org/test-261201.osm.pbf"
PBF = b"\x00\x00\x00\r\n\tOSMHeader\x18\x12\n\x10\x22\x0eOsmSchema-V0.6"
MD5 = hashlib.md5(PBF, usedforsecurity=False).hexdigest()


@pytest.fixture
def responses(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, httpx.Response]:
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OSM_EXTRACT_URL", URL)
    replies = {
        URL + ".md5": httpx.Response(200, text=f"{MD5}  test-latest.osm.pbf\n"),
        URL: httpx.Response(307, headers={"Location": DATED}),
        DATED: httpx.Response(200, content=PBF),
    }

    def respond(request: httpx.Request) -> httpx.Response:
        return replies[str(request.url)]

    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "AsyncClient", client)
    return replies


def test_command_and_monthly_job_refresh_the_same_file(
    responses: dict[str, httpx.Response], eager_jobs: None, tmp_path: Path
) -> None:
    path = tmp_path / "data" / "osm" / "region.osm.pbf"
    result = CliRunner().invoke(cli, ["osm", "refresh"])
    assert result.exit_code == 0, result.output
    assert str(path) in result.output
    assert path.read_bytes() == PBF

    entry = celery_app.conf.beat_schedule["refresh-osm-extract"]
    assert entry["schedule"] == crontab(day_of_month=1, hour=6, minute=15)
    assert entry["task"] == jobs.refresh_osm_extract.name
    updated = PBF + b"new block"
    digest = hashlib.md5(updated, usedforsecurity=False).hexdigest()
    responses[URL + ".md5"] = httpx.Response(200, text=f"{digest}  test-latest.osm.pbf\n")
    responses[DATED] = httpx.Response(200, content=updated)
    assert celery_app.tasks[entry["task"]].apply().get() == str(path)
    assert path.read_bytes() == updated
    assert list(path.parent.iterdir()) == [path]


async def interrupted() -> AsyncIterator[bytes]:
    yield PBF[:10]
    assert get_settings().osm_extract_file.read_bytes() == PBF
    raise httpx.ReadError("connection lost")


@pytest.mark.parametrize(
    ("url", "response", "message"),
    [
        (DATED, httpx.Response(200, content=PBF[:-1]), "checksum mismatch"),
        (DATED, httpx.Response(200, content=interrupted()), "connection lost"),
        (DATED, httpx.Response(200, content=b""), "empty OpenStreetMap extract"),
        (URL + ".md5", httpx.Response(404), "404"),
        (URL + ".md5", httpx.Response(200, text="bad checksum"), "invalid checksum"),
        (URL + ".md5", httpx.Response(200, text=f"{MD5}  other.osm.pbf\n"), "invalid checksum"),
        (URL + ".md5", httpx.Response(200, content=b"x" * 1025), "oversized checksum"),
        (URL, httpx.Response(302, headers={"Location": "http://maps.example.org/"}), "HTTPS"),
    ],
)
def test_failed_refresh_preserves_verified_file(
    responses: dict[str, httpx.Response], url: str, response: httpx.Response, message: str
) -> None:
    path = get_settings().osm_extract_file
    assert CliRunner().invoke(cli, ["osm", "refresh"]).exit_code == 0
    responses[url] = response

    result = CliRunner().invoke(cli, ["osm", "refresh"])
    assert result.exit_code == 1
    assert message in result.output
    assert path.read_bytes() == PBF
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.asyncio
async def test_failed_first_download_leaves_no_extract(
    responses: dict[str, httpx.Response],
) -> None:
    responses[DATED] = httpx.Response(503)
    with pytest.raises(osm.ExtractError, match="503"):
        await osm.refresh_extract(get_settings())
    assert not get_settings().osm_extract_file.exists()


@pytest.mark.parametrize("url", ["http://example.org/a.pbf", URL + "?key=foo", URL + ".md5"])
def test_bad_extract_url(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("OSM_EXTRACT_URL", url)
    with pytest.raises(ConfigError, match="OSM_EXTRACT_URL"):
        get_settings()
