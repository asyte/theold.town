"""One contract for every storage backend: each test runs against `LocalStorage` and
against `S3Storage` talking to moto, an S3 that runs in this process (no network, no
containers)."""

import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import boto3
import httpx
import pytest
from fastapi.testclient import TestClient
from moto.moto_server.threaded_moto_server import ThreadedMotoServer

from app.config import get_settings
from app.main import create_app
from app.storage import (
    IMMUTABLE,
    PRIVATE_DEFAULT,
    PUBLIC_DEFAULT,
    InvalidKeyError,
    NotFoundError,
    PrivateKeyError,
    Storage,
    storage_dependency,
)
from app.storage import s3 as s3_module
from app.storage.keys import Area
from app.storage.local import LocalStorage
from app.storage.s3 import S3Storage

pytestmark = pytest.mark.asyncio

SECRET = "test-secret-key-that-is-long-enough-000000"
REGION = "us-east-1"
CDN = "https://media.example.org"

Fetch = Callable[[str], Awaitable[httpx.Response]]


@pytest.fixture(scope="session")
def moto_endpoint() -> Iterator[str]:
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


@pytest.fixture
def s3_storage(moto_endpoint: str, monkeypatch: pytest.MonkeyPatch) -> S3Storage:
    # moto checks nothing, but botocore wants credentials of some kind.
    for name in ("AWS_PROFILE", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
        monkeypatch.delenv(name, raising=False)
    suffix = uuid.uuid4().hex[:12]
    private, public = f"private-{suffix}", f"public-{suffix}"
    client = boto3.client(
        "s3",
        endpoint_url=moto_endpoint,
        region_name=REGION,
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    for bucket in (private, public):
        client.create_bucket(Bucket=bucket)
    return S3Storage(
        private_bucket=private,
        public_bucket=public,
        public_base_url=CDN,
        endpoint_url=moto_endpoint,
        region=REGION,
        access_key_id="test",
        secret_access_key="test",
    )


@pytest.fixture
def local_storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage", secret_key=SECRET)


@pytest.fixture(params=["local", "s3"])
def storage(request: pytest.FixtureRequest) -> Storage:
    result: Storage = request.getfixturevalue(f"{request.param}_storage")
    return result


@pytest.fixture
def fetch(storage: Storage) -> Fetch:
    """GET a URL the storage gave out: through the app for local storage, over HTTP
    from moto for S3."""
    if isinstance(storage, LocalStorage):
        app = create_app(get_settings())
        app.dependency_overrides[storage_dependency] = lambda: storage
        client = TestClient(app)

        async def through_app(url: str) -> httpx.Response:
            return client.get(url, headers={"Host": "admin.theold.town"})

        return through_app

    async def over_http(url: str) -> httpx.Response:
        async with httpx.AsyncClient() as client:
            return await client.get(url)

    return over_http


async def chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


# --- Writing and reading ---------------------------------------------------------


async def test_put_then_get(storage: Storage) -> None:
    await storage.put("pontiac/web/a.webp", b"webp bytes", content_type="image/webp")
    assert await storage.get("pontiac/web/a.webp") == b"webp bytes"
    assert await storage.exists("pontiac/web/a.webp")


async def test_put_replaces_the_file(storage: Storage) -> None:
    await storage.put("pontiac/web/a.webp", b"old", content_type="image/webp")
    await storage.put("pontiac/web/a.webp", b"new", content_type="image/webp")
    assert await storage.get("pontiac/web/a.webp") == b"new"


async def test_content_type_and_cache_header_are_kept(storage: Storage) -> None:
    await storage.put(
        "pontiac/web/a.webp", b"1234", content_type="image/webp", cache_control=IMMUTABLE
    )
    info = await storage.head("pontiac/web/a.webp")
    assert (info.size, info.content_type, info.cache_control) == (4, "image/webp", IMMUTABLE)


async def test_public_files_default_to_a_short_cache(storage: Storage) -> None:
    await storage.put("pontiac/tiles/a.pmtiles", b"x", content_type="application/vnd.pmtiles")
    assert (await storage.head("pontiac/tiles/a.pmtiles")).cache_control == PUBLIC_DEFAULT


async def test_private_files_are_never_cacheable(storage: Storage) -> None:
    await storage.put(
        "pontiac/originals/a.webp", b"x", content_type="image/webp", cache_control=IMMUTABLE
    )
    assert (await storage.head("pontiac/originals/a.webp")).cache_control == PRIVATE_DEFAULT


async def test_streamed_upload_in_many_parts(storage: Storage) -> None:
    # Larger than two S3 parts, so S3 sends it as a multipart upload.
    part = bytes(range(256)) * 4096  # 1 MiB
    count = 2 * s3_module.PART_SIZE // len(part) + 3
    await storage.put(
        "pontiac/exports/big.zip", chunks(*[part] * count), content_type="application/zip"
    )
    assert (await storage.head("pontiac/exports/big.zip")).size == len(part) * count
    received = [chunk async for chunk in storage.stream("pontiac/exports/big.zip")]
    assert b"".join(received) == part * count


async def test_a_failed_upload_leaves_nothing(storage: Storage) -> None:
    part = b"x" * (s3_module.PART_SIZE + 1)

    async def broken() -> AsyncIterator[bytes]:
        yield part
        yield part
        raise ConnectionResetError("upload cut off")

    await storage.put("pontiac/originals/a.webp", b"before", content_type="image/webp")
    with pytest.raises(ConnectionResetError):
        await storage.put("pontiac/originals/a.webp", broken(), content_type="image/webp")
    assert await storage.get("pontiac/originals/a.webp") == b"before"
    with pytest.raises(ConnectionResetError):
        await storage.put("pontiac/originals/b.webp", broken(), content_type="image/webp")
    assert not await storage.exists("pontiac/originals/b.webp")
    assert (await storage.size_of_namespace("pontiac")).private == len(b"before")


async def test_missing_files(storage: Storage) -> None:
    assert not await storage.exists("pontiac/web/missing.webp")
    with pytest.raises(NotFoundError):
        await storage.get("pontiac/web/missing.webp")
    with pytest.raises(NotFoundError):
        await storage.head("pontiac/web/missing.webp")
    with pytest.raises(NotFoundError):
        async for _ in storage.stream("pontiac/web/missing.webp"):
            pass


async def test_delete(storage: Storage) -> None:
    await storage.put("pontiac/thumbs/a.webp", b"x", content_type="image/webp")
    await storage.delete("pontiac/thumbs/a.webp")
    assert not await storage.exists("pontiac/thumbs/a.webp")
    await storage.delete("pontiac/thumbs/a.webp")  # already gone: not an error


# --- Namespaces -----------------------------------------------------------------


async def test_ensure_namespace_can_run_again(storage: Storage) -> None:
    await storage.ensure_namespace("pontiac")
    await storage.ensure_namespace("pontiac")
    with pytest.raises(InvalidKeyError):
        await storage.ensure_namespace("../pontiac")


async def test_size_of_namespace_counts_each_area(storage: Storage) -> None:
    await storage.ensure_namespace("pontiac")
    assert (await storage.size_of_namespace("pontiac")).total == 0
    await storage.put("pontiac/originals/a.webp", b"x" * 10, content_type="image/webp")
    await storage.put("pontiac/web/a.webp", b"x" * 3, content_type="image/webp")
    await storage.put("pontiac/web/b/c.webp", b"x" * 4, content_type="image/webp")
    # Another namespace whose name starts the same way is not counted.
    await storage.put("pontiac-east/web/a.webp", b"x" * 100, content_type="image/webp")
    size = await storage.size_of_namespace("pontiac")
    assert (size.private, size.public, size.total) == (10, 7, 17)


async def test_a_namespace_cannot_reach_another(storage: Storage) -> None:
    await storage.put("hudson/web/a.webp", b"hudson's", content_type="image/webp")
    pontiac = storage.namespace("pontiac")
    with pytest.raises(NotFoundError):
        await pontiac.get("web/a.webp")
    for path in ("../hudson/web/a.webp", "web/../../hudson/web/a.webp", "/hudson/web/a.webp"):
        with pytest.raises(InvalidKeyError):
            await pontiac.get(path)
        with pytest.raises(InvalidKeyError):
            await pontiac.put(path, b"x", content_type="image/webp")
        with pytest.raises(InvalidKeyError):
            await pontiac.delete(path)
    assert await storage.get("hudson/web/a.webp") == b"hudson's"


async def test_namespace_view(storage: Storage) -> None:
    pontiac = storage.namespace("pontiac")
    await pontiac.ensure()
    await pontiac.put("web/a.webp", b"abc", content_type="image/webp")
    assert await storage.get("pontiac/web/a.webp") == b"abc"
    assert await pontiac.get("web/a.webp") == b"abc"
    assert b"".join([c async for c in pontiac.stream("web/a.webp")]) == b"abc"
    assert (await pontiac.head("web/a.webp")).size == 3
    assert (await pontiac.size()).public == 3
    assert pontiac.public_url("web/a.webp") == storage.public_url("pontiac/web/a.webp")
    await pontiac.delete("web/a.webp")
    assert not await pontiac.exists("web/a.webp")


@pytest.mark.parametrize(
    "key",
    ["../outside/web/a.webp", "pontiac/web/../../../a", "pontiac\\web\\a.webp", "C:/x/y"],
)
async def test_path_traversal_is_refused(storage: Storage, key: str) -> None:
    with pytest.raises(InvalidKeyError):
        await storage.put(key, b"x", content_type="image/webp")
    with pytest.raises(InvalidKeyError):
        await storage.get(key)


@pytest.mark.parametrize("key", ["pontiac\n/web/a.webp", "pontiac/web/a.webp\n"])
async def test_trailing_newline_is_refused_before_backend_access(
    storage: Storage, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    put, get = AsyncMock(), AsyncMock()
    monkeypatch.setattr(storage, "_put", put)
    monkeypatch.setattr(storage, "_get", get)
    with pytest.raises(InvalidKeyError):
        await storage.put(key, b"x", content_type="image/webp")
    with pytest.raises(InvalidKeyError):
        await storage.get(key)
    put.assert_not_called()
    get.assert_not_called()


# --- URLs -----------------------------------------------------------------------


@pytest.mark.parametrize("folder", ["originals", "thumbs", "exports", "permissions"])
async def test_a_private_key_never_gets_a_public_url(storage: Storage, folder: str) -> None:
    with pytest.raises(PrivateKeyError):
        storage.public_url(f"pontiac/{folder}/a.webp")
    with pytest.raises(PrivateKeyError):
        storage.namespace("pontiac").public_url(f"{folder}/a.webp")


async def test_public_url_ends_with_the_key(storage: Storage) -> None:
    assert storage.public_url("pontiac/tiles/a.pmtiles").endswith("/pontiac/tiles/a.pmtiles")


async def test_signed_url_fetches_a_private_file(storage: Storage, fetch: Fetch) -> None:
    await storage.put("pontiac/originals/a.webp", b"original", content_type="image/webp")
    url = await storage.namespace("pontiac").signed_url("originals/a.webp", timedelta(minutes=5))
    response = await fetch(url)
    assert response.status_code == 200
    assert response.content == b"original"
    assert response.headers["content-type"] == "image/webp"


async def test_signed_urls_are_for_private_files_only(storage: Storage) -> None:
    with pytest.raises(PrivateKeyError):
        await storage.signed_url("pontiac/web/a.webp", timedelta(minutes=5))


@pytest.mark.parametrize("ttl", [timedelta(0), timedelta(days=8)])
async def test_signed_url_lifetime_is_limited(storage: Storage, ttl: timedelta) -> None:
    with pytest.raises(ValueError, match="between"):
        await storage.signed_url("pontiac/originals/a.webp", ttl)


async def test_purge_without_a_cdn_does_nothing(storage: Storage) -> None:
    await storage.purge([storage.public_url("pontiac/web/a.webp")])


# --- Local disk only --------------------------------------------------------------


async def test_local_metadata_at_filename_limit(local_storage: LocalStorage) -> None:
    # The longest name is also the legacy metadata filename for the shortest.
    prefix = "pontiac/web/" + "a" * 250
    meta = local_storage.area_root(Area.PUBLIC) / ".meta"
    objects = {
        prefix: (b"short", "image/png"),
        prefix + "b": (b"long", "image/webp"),
        prefix + ".json": (b"longest", "image/jpeg"),
    }
    for key, (data, content_type) in objects.items():
        await local_storage.put(key, data, content_type=content_type, cache_control=IMMUTABLE)
    assert (meta / (prefix + ".json")).is_file()

    for key, (data, content_type) in objects.items():
        assert await local_storage.get(key) == data
        info = await local_storage.head(key)
        assert (info.content_type, info.cache_control) == (content_type, IMMUTABLE)
        await local_storage.delete(key)
        assert not await local_storage.exists(key)
    assert not any(path.is_file() for path in meta.rglob("*"))


async def test_long_original_metadata_path(tmp_path: Path) -> None:
    # With an 88-character root the object path is 249 characters and the JSON
    # path is 260. A longer pytest temporary directory exercises the same limit.
    root = tmp_path / ("r" * max(1, 87 - len(str(tmp_path))))
    storage = LocalStorage(root, secret_key=SECRET)
    namespace = "a" * 63
    key = f"{namespace}/originals/{uuid.uuid4()}/{uuid.uuid4()}.webp"
    await storage.put(key, b"first", content_type="application/octet-stream")
    assert (await storage.head(key)).content_type == "application/octet-stream"
    await storage.put(key, b"second", content_type="image/webp")
    assert await storage.get(key) == b"second"
    assert (await storage.head(key)).content_type == "image/webp"
    assert (await storage.size_of_namespace(namespace)).private == len(b"second")
    await storage.delete(key)
    assert not await storage.exists(key)


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("failure", ["metadata", "object"])
async def test_failed_local_replace_preserves_bytes_and_headers(
    local_storage: LocalStorage, monkeypatch: pytest.MonkeyPatch, overwrite: bool, failure: str
) -> None:
    key = "pontiac/web/a.webp"
    area = local_storage.area_root(Area.PUBLIC)
    metadata = area / ".meta" / (key + ".json")
    if overwrite:
        await local_storage.put(key, b"old", content_type="image/png", cache_control=IMMUTABLE)

    replace = os.replace
    blocked = metadata if failure == "metadata" else area / key

    def fail_replace(src: Path, dst: Path) -> None:
        if dst == blocked:
            raise PermissionError("replacement failed")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(PermissionError, match="replacement failed"):
        await local_storage.put(key, b"new bytes", content_type="image/webp")

    if overwrite:
        assert await local_storage.get(key) == b"old"
        info = await local_storage.head(key)
        assert (info.content_type, info.cache_control) == ("image/png", IMMUTABLE)
    else:
        assert not await local_storage.exists(key)
        assert not metadata.exists()
    assert not list((area / ".tmp").iterdir())


# --- S3 only ----------------------------------------------------------------------


async def test_s3_aborts_a_failed_multipart_upload(
    s3_storage: S3Storage, moto_endpoint: str
) -> None:
    async def broken() -> AsyncIterator[bytes]:
        yield b"x" * (s3_module.PART_SIZE + 1)
        raise ConnectionResetError("upload cut off")

    with pytest.raises(ConnectionResetError):
        await s3_storage.put("pontiac/exports/a.zip", broken(), content_type="application/zip")
    client = boto3.client(
        "s3",
        endpoint_url=moto_endpoint,
        region_name=REGION,
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    pending = client.list_multipart_uploads(Bucket=s3_storage.buckets[Area.PRIVATE])
    assert pending.get("Uploads", []) == []
