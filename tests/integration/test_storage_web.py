"""The app serving files from local storage (app/storage/web.py)."""

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from app.storage import IMMUTABLE, Storage, get_storage, storage_dependency
from app.storage.local import LocalStorage

ADMIN = {"Host": "admin.theold.town"}
PONTIAC = {"Host": "pontiac.theold.town"}
TILES = bytes(range(256)) * 40  # 10,240 bytes


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    storage = LocalStorage(tmp_path / "storage", secret_key="k" * 40)
    asyncio.run(_fill(storage))
    return storage


async def _fill(storage: Storage) -> None:
    await storage.put(
        "pontiac/tiles/basemap.pmtiles",
        TILES,
        content_type="application/vnd.pmtiles",
        cache_control=IMMUTABLE,
    )
    await storage.put("pontiac/web/a.webp", b"webp", content_type="image/webp")
    await storage.put("pontiac/web/page.html", b"<script>1</script>", content_type="text/html")
    await storage.put("pontiac/originals/a.webp", b"original", content_type="image/webp")
    await storage.put("pontiac/permissions/letter.pdf", b"private", content_type="application/pdf")


@pytest.fixture
def client(storage: LocalStorage) -> Iterator[TestClient]:
    app = create_app(get_settings())
    app.dependency_overrides[storage_dependency] = lambda: storage
    with TestClient(app) as client:
        yield client


def signed(storage: LocalStorage, key: str, ttl: timedelta = timedelta(minutes=5)) -> str:
    return asyncio.run(storage.signed_url(key, ttl))


def test_public_file_with_its_headers(client: TestClient) -> None:
    response = client.get("/media/pontiac/tiles/basemap.pmtiles", headers=PONTIAC)
    assert response.status_code == 200
    assert response.content == TILES
    assert response.headers["content-type"] == "application/vnd.pmtiles"
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.headers["accept-ranges"] == "bytes"
    assert "sandbox" in response.headers["content-security-policy"]


@pytest.mark.parametrize("host", ["theold.town", "admin.theold.town", "hudson.theold.town"])
def test_public_files_are_served_on_every_site(client: TestClient, host: str) -> None:
    response = client.get("/media/pontiac/web/a.webp", headers={"Host": host})
    assert response.status_code == 200
    assert "content-disposition" not in response.headers


def test_not_on_unknown_hosts(client: TestClient) -> None:
    assert client.get("/media/pontiac/web/a.webp", headers={"Host": "x.example"}).status_code == 404


def test_range_request(client: TestClient) -> None:
    response = client.get(
        "/media/pontiac/tiles/basemap.pmtiles", headers={**PONTIAC, "Range": "bytes=100-199"}
    )
    assert response.status_code == 206
    assert response.content == TILES[100:200]
    assert response.headers["content-range"] == f"bytes 100-199/{len(TILES)}"


def test_range_from_the_end(client: TestClient) -> None:
    response = client.get(
        "/media/pontiac/tiles/basemap.pmtiles", headers={**PONTIAC, "Range": "bytes=-16"}
    )
    assert response.status_code == 206
    assert response.content == TILES[-16:]


def test_range_past_the_end(client: TestClient) -> None:
    response = client.get(
        "/media/pontiac/tiles/basemap.pmtiles", headers={**PONTIAC, "Range": "bytes=99999-"}
    )
    assert response.status_code == 416


def test_head(client: TestClient) -> None:
    response = client.head("/media/pontiac/tiles/basemap.pmtiles", headers=PONTIAC)
    assert response.status_code == 200
    assert response.headers["content-length"] == str(len(TILES))
    assert response.content == b""


def test_files_other_than_images_are_downloads(client: TestClient) -> None:
    response = client.get("/media/pontiac/web/page.html", headers=PONTIAC)
    assert response.headers["content-disposition"] == "attachment"


@pytest.mark.parametrize(
    "path",
    [
        "/media/pontiac/originals/a.webp",  # private, by the public route
        "/media/pontiac/web/missing.webp",
        "/media/pontiac/web",
        "/media/pontiac/web/..%2Foriginals%2Fa.webp",
        "/media/pontiac/web/..%5C..%5Coriginals%5Ca.webp",
        "/media/.meta/pontiac/web/a.webp.json",
    ],
)
def test_private_missing_and_bad_keys_are_not_found(client: TestClient, path: str) -> None:
    assert client.get(path, headers=PONTIAC).status_code == 404


def test_private_file_with_a_signed_url(client: TestClient, storage: LocalStorage) -> None:
    url = signed(storage, "pontiac/originals/a.webp")
    response = client.get(url, headers=ADMIN)
    assert response.status_code == 200
    assert response.content == b"original"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-robots-tag"] == "noindex"


def test_permission_document_has_no_public_route(client: TestClient, storage: LocalStorage) -> None:
    key = "pontiac/permissions/letter.pdf"
    for host in (PONTIAC, ADMIN, {"Host": "theold.town"}):
        assert client.get(f"/media/{key}", headers=host).status_code == 404
        assert client.get(f"/media-private/{key}", headers=host).status_code == 404
    assert client.get(signed(storage, key), headers=PONTIAC).status_code == 404


def test_signed_urls_work_only_on_the_admin_host(client: TestClient, storage: LocalStorage) -> None:
    url = signed(storage, "pontiac/originals/a.webp")
    assert client.get(url, headers=PONTIAC).status_code == 404


def test_signed_url_must_match_its_file(client: TestClient, storage: LocalStorage) -> None:
    url = signed(storage, "pontiac/originals/a.webp")
    other = url.replace("pontiac/originals/a.webp", "pontiac/originals/b.webp")
    assert client.get(other, headers=ADMIN).status_code == 404
    unsigned = url.split("?")[0]
    assert client.get(unsigned, headers=ADMIN).status_code == 404
    tampered = url[:-4] + ("0000" if not url.endswith("0000") else "1111")
    assert client.get(tampered, headers=ADMIN).status_code == 404


@pytest.mark.parametrize(
    ("expires", "signature"),
    [
        pytest.param(str(2**40), "0" * 63 + "é", id="non-ascii-signature"),
        pytest.param(str(2**40), "0" * 63, id="short-signature"),
        pytest.param(str(2**40), "g" * 64, id="non-hex-signature"),
        pytest.param("9" * 5000, "0" * 64, id="oversized-expiry"),
        pytest.param("tomorrow", "0" * 64, id="non-numeric-expiry"),
    ],
)
def test_malformed_signed_url(client: TestClient, expires: str, signature: str) -> None:
    response = client.get(
        "/media-private/pontiac/originals/a.webp",
        params={"expires": expires, "signature": signature},
        headers=ADMIN,
    )
    assert response.status_code == 404


def test_expired_signed_url(
    client: TestClient, storage: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = signed(storage, "pontiac/originals/a.webp", timedelta(seconds=60))
    assert client.get(url, headers=ADMIN).status_code == 200
    real_time = __import__("time").time
    monkeypatch.setattr("app.storage.local.time.time", lambda: real_time() + 61)
    assert client.get(url, headers=ADMIN).status_code == 404


def test_a_signed_url_cannot_reach_public_files(client: TestClient, storage: LocalStorage) -> None:
    expires = 2**40
    key = "pontiac/web/a.webp"
    url = f"/media-private/{key}?expires={expires}&signature={storage.sign(key, expires)}"
    assert client.get(url, headers=ADMIN).status_code == 404


def test_default_storage_is_local_under_the_storage_folder(tmp_path: Path) -> None:
    # Tests run from an empty folder (tests/conftest.py), so "storage" is in it.
    storage = get_storage()
    assert isinstance(storage, LocalStorage)
    assert storage.root == (tmp_path / "storage").resolve()


def test_nothing_is_served_with_s3_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "STORAGE_BACKEND": "s3",
        "S3_ACCESS_KEY_ID": "id",
        "S3_SECRET_ACCESS_KEY": "secret",
        "S3_PRIVATE_BUCKET": "private",
        "S3_PUBLIC_BUCKET": "public",
        "CDN_BASE_URL": "https://media.example.org",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    client = TestClient(create_app())
    assert client.get("/media/pontiac/web/a.webp", headers=PONTIAC).status_code == 404
    assert client.get("/media-private/pontiac/originals/a.webp", headers=ADMIN).status_code == 404
