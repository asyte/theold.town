"""Keep one verified regional OpenStreetMap extract for local address search."""

import hashlib
import re
import tempfile
from pathlib import Path

import httpx

from app.config import Settings


class ExtractError(Exception):
    """The regional extract could not be downloaded, verified or installed."""


async def _require_https(request: httpx.Request) -> None:
    # Geofabrik redirects the latest PBF to a dated file.
    if request.url.scheme != "https":
        raise ExtractError("refusing a redirect outside HTTPS")


async def _checksum(client: httpx.AsyncClient, url: str) -> str:
    """Read Geofabrik's single md5sum line for the configured filename."""
    async with client.stream("GET", url + ".md5") as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > 1024:
                raise ExtractError("oversized checksum file")

    match = re.fullmatch(rb"([0-9a-fA-F]{32})[ \t]+\*?([^\s]+)\r?\n?", body)
    filename = url.rsplit("/", 1)[-1]
    if not match or match[2] != filename.encode():
        raise ExtractError(f"invalid checksum file for {filename}")
    return match[1].decode().lower()


async def _download(client: httpx.AsyncClient, url: str, target: Path) -> None:
    expected = await _checksum(client, url)
    # MD5 is the provider's transfer checksum. HTTPS authenticates the source.
    digest = hashlib.md5(usedforsecurity=False)
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        with target.open("wb") as output:
            async for chunk in response.aiter_bytes():
                output.write(chunk)
                digest.update(chunk)
            if not output.tell():
                raise ExtractError("empty OpenStreetMap extract")
    if digest.hexdigest() != expected:
        raise ExtractError("OpenStreetMap checksum mismatch")


async def refresh_extract(settings: Settings) -> Path:
    """Replace the local PBF only after the full download passes verification."""
    destination = settings.osm_extract_file
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Stage on the same filesystem and close the file before replacing it on Windows.
        with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
            staged = Path(folder) / destination.name
            async with httpx.AsyncClient(
                headers={"User-Agent": "TheOldTown (+https://theold.town)"},
                timeout=120,
                follow_redirects=True,
                event_hooks={"request": [_require_https]},
            ) as client:
                await _download(client, str(settings.osm_extract_url), staged)
            staged.replace(destination)
    except (httpx.HTTPError, OSError) as exc:
        raise ExtractError(f"cannot refresh {destination}: {exc}") from exc
    return destination
