"""Static files with content-hash URLs and cache headers (app/templating.py)."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import templating
from app.main import create_app
from app.templating import IMMUTABLE, REVALIDATE, static_url

HOST = {"Host": "pontiac.theold.town"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_static_url_carries_a_content_hash() -> None:
    url = static_url("css/base.css")
    path, version = url.split("?v=")
    assert path == "/static/css/base.css"
    assert len(version) == 12
    assert static_url("css/base.css") == url


def test_static_url_refuses_missing_files_and_other_folders() -> None:
    with pytest.raises(FileNotFoundError):
        static_url("css/no-such-file.css")
    with pytest.raises(ValueError, match="outside"):
        static_url("../templating.py")


def test_the_hash_changes_with_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(templating, "STATIC_DIR", tmp_path)
    asset = tmp_path / "site.css"
    asset.write_text("body { color: black }")
    first = static_url("site.css")
    asset.write_text("body { color: navy; }")
    os.utime(asset, ns=(1, 1))  # a different modification time, however fast the disk
    assert static_url("site.css") != first


def test_current_hash_is_cached_for_a_year(client: TestClient) -> None:
    response = client.get(static_url("css/base.css"), headers=HOST)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    assert response.headers["cache-control"] == IMMUTABLE


@pytest.mark.parametrize("query", ["", "?v=0123456789ab"])
def test_missing_or_old_hash_must_revalidate(client: TestClient, query: str) -> None:
    response = client.get(f"/static/css/base.css{query}", headers=HOST)
    assert response.status_code == 200
    assert response.headers["cache-control"] == REVALIDATE


def test_static_files_are_served_on_every_site(client: TestClient) -> None:
    url = static_url("css/base.css")
    for host in ("theold.town", "admin.theold.town", "pontiac.theold.town"):
        assert client.get(url, headers={"Host": host}).status_code == 200


def test_static_files_are_404_on_unknown_hosts(client: TestClient) -> None:
    assert client.get(static_url("css/base.css"), headers={"Host": "127.0.0.1"}).status_code == 404


@pytest.mark.parametrize(
    "path", ["/static/css/missing.css", "/static/../templating.py", "/static/%2e%2e/main.py"]
)
def test_missing_and_outside_files_are_404(client: TestClient, path: str) -> None:
    assert client.get(path, headers=HOST).status_code == 404
