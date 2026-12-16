"""Where images, map tiles and exports are kept: local disk or S3-compatible storage.

`STORAGE_BACKEND` picks the backend (`local` or `s3`); code asks for `get_storage()`
(or the `StorageDep` dependency in a route) and never needs to know which one it
got. Both pass the same contract tests (`tests/integration/test_storage_contract.py`).

Two areas, each with a folder per municipality (its namespace, `{municipality}/`):

| Area    | Bucket              | Folders                                         |
| ------- | ------------------- | ----------------------------------------------- |
| private | `S3_PRIVATE_BUCKET` | `originals/`, `thumbs/`, `exports/`, `permissions/` |
| public  | `S3_PUBLIC_BUCKET`  | `web/`, `tiles/`, `historical-maps/`            |

The folder in a key decides its area (`app/storage/keys.py`), so a file cannot end
up public by mistake: a private key never gets a public URL, only a short-lived
signed one (or, later, an admin-only route). Public files are served through the
CDN (`CDN_BASE_URL`); with local storage and no CDN, the app serves them itself,
with range requests, which PMTiles map tiles need (`app/storage/web.py`).

Keys are `/`-separated on every system, e.g. `pontiac/web/3f2a9c.webp`. Name public
files after a hash of their content and upload them with `cache_control=IMMUTABLE`,
so a changed image gets a new URL and the CDN never serves a stale one.

    storage = get_storage()
    files = storage.namespace("pontiac")
    await files.put("web/3f2a9c.webp", data, content_type="image/webp",
                    cache_control=IMMUTABLE)
    url = files.public_url("web/3f2a9c.webp")
"""

from typing import Annotated

from fastapi import Depends

from app.config import Settings, get_settings
from app.storage.base import (
    IMMUTABLE,
    PRIVATE_DEFAULT,
    PUBLIC_DEFAULT,
    Data,
    NamespaceSize,
    NamespaceStorage,
    NotFoundError,
    ObjectInfo,
    PrivateKeyError,
    Storage,
    StorageError,
)
from app.storage.keys import FOLDERS, SITE_NAMESPACE, Area, InvalidKeyError

__all__ = [
    "FOLDERS",
    "IMMUTABLE",
    "PRIVATE_DEFAULT",
    "PUBLIC_DEFAULT",
    "SITE_NAMESPACE",
    "Area",
    "Data",
    "InvalidKeyError",
    "NamespaceSize",
    "NamespaceStorage",
    "NotFoundError",
    "ObjectInfo",
    "PrivateKeyError",
    "Storage",
    "StorageDep",
    "StorageError",
    "close_storages",
    "get_storage",
    "storage_dependency",
]

_storages: dict[tuple[object, ...], Storage] = {}


def _identity(settings: Settings) -> tuple[object, ...]:
    if settings.storage_backend == "local":
        return (
            "local",
            settings.local_storage_dir.resolve(),
            settings.secret_key.get_secret_value(),
            settings.cdn_base_url,
        )
    secret = settings.s3_secret_access_key
    return (
        "s3",
        settings.s3_endpoint_url,
        settings.s3_region,
        settings.s3_access_key_id,
        secret.get_secret_value() if secret else None,
        settings.s3_private_bucket,
        settings.s3_public_bucket,
        settings.cdn_base_url,
    )


def _build(settings: Settings) -> Storage:
    if settings.storage_backend == "local":
        from app.storage.local import LocalStorage

        return LocalStorage(
            settings.local_storage_dir,
            secret_key=settings.secret_key.get_secret_value(),
            cdn_base_url=settings.cdn_base_url,
        )
    # Imported only when used: aioboto3 is slow to import.
    from app.storage.s3 import S3Storage

    # Settings checks these are set when STORAGE_BACKEND=s3 (app/config.py).
    assert settings.s3_private_bucket and settings.s3_public_bucket  # noqa: S101
    assert settings.cdn_base_url  # noqa: S101
    secret = settings.s3_secret_access_key
    return S3Storage(
        private_bucket=settings.s3_private_bucket,
        public_bucket=settings.s3_public_bucket,
        public_base_url=settings.cdn_base_url,
        endpoint_url=settings.s3_endpoint_url,
        region=settings.s3_region,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=secret.get_secret_value() if secret else None,
    )


def get_storage(settings: Settings | None = None) -> Storage:
    """The storage the settings choose, made once and shared."""
    if settings is None:
        settings = get_settings()
    identity = (*_identity(settings), settings.cloudflare_zone_id, settings.cloudflare_purge_token)
    storage = _storages.get(identity)
    if storage is None:
        storage = _build(settings)
        if settings.cloudflare_zone_id and settings.cloudflare_purge_token:
            storage.cloudflare = settings.cloudflare_zone_id, settings.cloudflare_purge_token
        _storages[identity] = storage
    return storage


async def close_storages() -> None:
    """Close every storage made so far. Called when the app shuts down."""
    storages = list(_storages.values())
    _storages.clear()
    for storage in storages:
        await storage.close()


def storage_dependency(settings: Annotated[Settings, Depends(get_settings)]) -> Storage:
    """FastAPI dependency: the app's storage. Tests may override it."""
    return get_storage(settings)


StorageDep = Annotated[Storage, Depends(storage_dependency)]
