"""Cloudflare purge requests use the selected storage's URLs and credentials."""

import json

import httpx
import pytest

from app.config import ConfigError, load_settings
from app.security_headers import image_page_headers
from app.storage import StorageError, get_storage


def test_incomplete_cloudflare_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_ZONE_ID", "a" * 32)
    with pytest.raises(ConfigError, match="CLOUDFLARE_PURGE_TOKEN"):
        load_settings(env_file=None)


@pytest.mark.asyncio
async def test_purge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.org/media")
    policy = image_page_headers(load_settings(env_file=None))["Content-Security-Policy"]
    assert "img-src 'self' data: https://cdn.example.org;" in policy
    direct = get_storage(load_settings(env_file=None))
    zone = "a" * 32
    monkeypatch.setenv("CLOUDFLARE_ZONE_ID", zone)
    monkeypatch.setenv("CLOUDFLARE_PURGE_TOKEN", "private-token")
    storage = get_storage(load_settings(env_file=None))
    assert direct is not storage
    urls = [storage.public_url(f"town/web/asset/{i}.webp") for i in range(101)]
    batches = []
    responses = iter([(200, True), (200, True), (200, False), (429, False)])

    async def send(
        client: httpx.AsyncClient, request: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == f"https://api.cloudflare.com/client/v4/zones/{zone}/purge_cache"
        assert request.headers["authorization"] == "Bearer private-token"
        batches.append(json.loads(request.content))
        status, success = next(responses)
        return httpx.Response(status, json={"success": success}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    await direct.purge(urls)
    await storage.purge(iter(urls))
    assert batches == [{"files": urls[:100]}, {"files": urls[100:]}]
    with pytest.raises(StorageError):
        await storage.purge(urls[:1])
    with pytest.raises(httpx.HTTPStatusError):
        await storage.purge(urls[:1])
