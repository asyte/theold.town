"""Stream one scan to temporary disk, then store just the two private WebPs."""

import hashlib
import logging
import uuid
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio

from app.config import Settings
from app.images import PreparedImage, prepare_image
from app.models.photo import ImageAsset, ImageKind
from app.storage import NamespaceStorage

logger = logging.getLogger(__name__)
WEBP = "image/webp"


class FileTooLarge(Exception):
    pass


async def _receive(data: AsyncIterable[bytes], path: Path, limit: int) -> str:
    checksum = hashlib.sha256()
    size = 0
    async with await anyio.open_file(path, "wb") as stream:
        async for chunk in data:
            size += len(chunk)
            if size > limit:
                raise FileTooLarge
            checksum.update(chunk)
            await stream.write(chunk)
    return checksum.hexdigest()


async def _store_webp(files: NamespaceStorage, key: str, path: Path) -> str:
    """Hash the exact bytes sent to storage in the same pass."""
    digest = hashlib.sha256()

    async def chunks() -> AsyncIterator[bytes]:
        async with await anyio.open_file(path, "rb") as stream:
            while chunk := await stream.read(256 * 1024):
                digest.update(chunk)
                yield chunk

    await files.put(key, chunks(), content_type=WEBP)
    return digest.hexdigest()


async def discard(files: NamespaceStorage, asset: ImageAsset) -> None:
    """A cleanup failure must not mask a failed upload or undo a committed one."""
    for key in (asset.storage_key, asset.thumbnail_key):
        try:
            await files.delete(key)
        except Exception:  # Local or S3 backend, including transport errors.
            logger.exception("Could not remove private image %s", key)


@asynccontextmanager
async def store_image(
    data: AsyncIterable[bytes],
    photo_id: uuid.UUID,
    files: NamespaceStorage,
    settings: Settings,
    kind: ImageKind = ImageKind.ORIGINAL,
) -> AsyncIterator[ImageAsset]:
    """The caller commits the asset inside the block. Remove the new files if
    either write or the database transaction fails.
    """
    with TemporaryDirectory() as folder:
        path = Path(folder) / "scan"
        checksum = await _receive(data, path, settings.max_image_bytes)

        def process() -> PreparedImage:
            return prepare_image(
                path, max_pixels=settings.max_image_pixels, edge=settings.max_image_edge
            )

        image = await anyio.to_thread.run_sync(process)
        asset_id = uuid.uuid4()
        asset = ImageAsset(
            id=asset_id,
            photograph_id=photo_id,
            kind=kind,
            storage_key=f"originals/{photo_id}/{asset_id}.webp",
            checksum=checksum,
            received_width=image.received_width,
            received_height=image.received_height,
            stored_width=image.width,
            stored_height=image.height,
            mime_type=WEBP,
            file_size=image.original.stat().st_size,
        )
        try:
            asset.stored_checksum = await _store_webp(files, asset.storage_key, image.original)
            asset.thumbnail_checksum = await _store_webp(files, asset.thumbnail_key, image.thumb)
            yield asset
        except BaseException:
            with anyio.CancelScope(shield=True):
                await discard(files, asset)
            raise
