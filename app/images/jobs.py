"""Make storage agree with the committed visibility of each version."""

import asyncio
import hashlib
import uuid
from datetime import timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import utc_now
from app.images import web_images
from app.images.removals import remove_retired
from app.jobs import enqueue, job, job_session
from app.models.municipality import Municipality
from app.models.photo import (
    ALTERED,
    DerivativeStatus,
    ImageAsset,
    PermissionDocument,
    Photograph,
    PhotoMove,
    PrivateFileRemoval,
    WebFileSet,
)
from app.storage import IMMUTABLE, NamespaceStorage, get_storage

STALE_AFTER = timedelta(minutes=15)


@job(name="app.images.move_photo")
async def move_photo(photo_id: str) -> None:
    """Only committed moves count. A redelivery resumes at the first missing file."""
    key = uuid.UUID(photo_id)
    storage = get_storage()
    async with job_session() as db:
        namespace = await db.scalar(
            select(Municipality.storage_key)
            .join(Photograph, Photograph.municipality_id == Municipality.id)
            .where(Photograph.id == key)
            .with_for_update(of=Photograph)
        )
        move = await db.get(PhotoMove, key)
        if move is None or namespace is None:
            return
        source = storage.namespace(move.source)
        target = storage.namespace(namespace)
        assets = await db.scalars(select(ImageAsset).where(ImageAsset.photograph_id == key))
        documents = await db.scalars(
            select(PermissionDocument).where(PermissionDocument.photograph_id == key)
        )
        paths = [doc.storage_key for doc in documents]
        for asset in assets:
            paths.append(asset.storage_key)
            if await source.exists(asset.thumbnail_key):
                paths.append(asset.thumbnail_key)
        for path in paths:
            if not await target.exists(path):
                info = await source.head(path)
                await target.put(path, source.stream(path), content_type=info.content_type)
        for path in paths:
            await source.delete(path)
        await db.delete(move)
        await db.commit()


async def _remove(files: NamespaceStorage, paths: set[str]) -> None:
    if paths:
        urls = [files.public_url(path) for path in sorted(paths)]
        for path in paths:
            await files.delete(path)
        await files.storage.purge(urls)


async def _published(db: AsyncSession, asset_id: uuid.UUID) -> tuple[ImageAsset, str] | None:
    """Lock in the same order as a status change, then re-read the version."""
    row = (
        await db.execute(
            select(Photograph.is_public.label("published"), Municipality.storage_key)
            .select_from(Photograph)
            .join(Municipality, Municipality.id == Photograph.municipality_id)
            .join(ImageAsset, ImageAsset.photograph_id == Photograph.id)
            .where(ImageAsset.id == asset_id)
            .with_for_update(of=Photograph)
        )
    ).one_or_none()
    if row is None or not row.published:
        return None
    asset = await db.scalar(
        select(ImageAsset)
        .where(ImageAsset.id == asset_id, ImageAsset.review_allows_publication())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if asset is None:
        return None
    return asset, row.storage_key


async def _running(
    db: AsyncSession, key: uuid.UUID, namespace: str, source: str
) -> ImageAsset | None:
    """The image can be hidden, replaced or regenerated between transactions."""
    current = await _published(db, key)
    if current is None or current[1] != namespace:
        return None
    asset = current[0]
    if asset.storage_key != source or asset.derivative_status != DerivativeStatus.RUNNING:
        return None
    return asset


def _names(asset_id: uuid.UUID, checksums: dict[str, str]) -> dict[str, str]:
    keys = {}
    for label, digest in checksums.items():
        suffix = "jpg" if label == "og" else "webp"
        keys[label] = f"web/{asset_id}/{label}-{digest[:24]}.{suffix}"
    return keys


@job(name="app.images.update_web_images")
async def update_web_images(asset_id: str) -> None:
    """A delayed delete or retry always follows the latest publication decision."""
    key = uuid.UUID(asset_id)
    storage = get_storage()
    async with job_session() as db:
        current = await _published(db, key)
        if current is None:
            record = await db.get(WebFileSet, key, with_for_update=True, populate_existing=True)
            if record:
                await _remove(storage.namespace(record.namespace), set(record.paths))
                await db.delete(record)
            await db.commit()
            return

        asset, namespace = current
        if asset.derivative_status == DerivativeStatus.READY or (
            asset.derivative_status == DerivativeStatus.RUNNING
            and asset.updated_at > utc_now() - STALE_AFTER
        ):
            return
        files = storage.namespace(namespace)
        source = asset.storage_key
        asset.derivative_status = DerivativeStatus.RUNNING
        asset.updated_at = utc_now()
        await db.commit()
        try:
            # A replacement must lose the old files even if decoding its new
            # source fails. A manual refresh keeps the last good set online.
            if not asset.derivative_keys:
                if await _running(db, key, namespace, source) is None:
                    return
                previous = await db.get(WebFileSet, key, populate_existing=True)
                if previous:
                    await _remove(storage.namespace(previous.namespace), set(previous.paths))
                    await db.delete(previous)
                await db.commit()

            # Read and encode without holding a lock that would delay a takedown.
            images = await asyncio.to_thread(web_images, await files.get(source))
            checksums = {label: hashlib.sha256(data).hexdigest() for label, data in images.items()}
            keys = _names(key, checksums)
            active = await _running(db, key, namespace, source)
            if active is None:
                return
            record = await db.get(WebFileSet, key, populate_existing=True)
            if record is None:
                record = WebFileSet(asset_id=key, namespace=namespace, paths=[])
                db.add(record)
            # Register candidates before the first write. Even a killed worker
            # leaves all the paths a later takedown needs, including old sizes.
            record.paths = sorted(set(record.paths).union(keys.values()))
            if active.kind in ALTERED:
                active.web_checksums = sorted(set(active.web_checksums).union(checksums.values()))
            await db.commit()

            active = await _running(db, key, namespace, source)
            if active is None:
                return
            record = await db.get_one(WebFileSet, key, populate_existing=True)
            for label, path in keys.items():
                mime = "image/jpeg" if label == "og" else "image/webp"
                await files.put(path, images[label], content_type=mime, cache_control=IMMUTABLE)
            await _remove(files, set(record.paths).difference(keys.values()))
            record.paths = sorted(keys.values())
            active.derivative_keys = keys
            active.derivative_status = DerivativeStatus.READY
            await db.commit()
        except Exception:
            await db.rollback()
            active = await _running(db, key, namespace, source)
            if active is not None:
                active.derivative_status = DerivativeStatus.FAILED
                await db.commit()
            raise  # Celery backs off and retries.


@job(name="app.images.reconcile_web_images")
async def reconcile_web_images() -> None:
    """Recover a lost enqueue, a dead worker, or a deletion that outlived its retries."""
    async with job_session() as db:
        for photo_id in await db.scalars(select(PhotoMove.photograph_id)):
            enqueue(move_photo, str(photo_id), dedupe_key=str(photo_id))
        unfinished = await db.scalars(
            select(ImageAsset.id)
            .join(Photograph)
            .where(
                Photograph.is_public,
                ImageAsset.review_allows_publication(),
                or_(
                    ImageAsset.derivative_status.in_(
                        [DerivativeStatus.ABSENT, DerivativeStatus.PENDING]
                    ),
                    and_(
                        ImageAsset.derivative_status == DerivativeStatus.RUNNING,
                        ImageAsset.updated_at < utc_now() - STALE_AFTER,
                    ),
                ),
            )
        )
        retired = await db.scalars(
            select(WebFileSet.asset_id)
            .outerjoin(ImageAsset, ImageAsset.id == WebFileSet.asset_id)
            .outerjoin(Photograph, Photograph.id == ImageAsset.photograph_id)
            .where(
                or_(
                    Photograph.id.is_(None),
                    ~Photograph.is_public,
                    ~ImageAsset.review_allows_publication(),
                )
            )
        )
        for key in [*retired, *unfinished]:
            enqueue(update_web_images, str(key), dedupe_key=str(key))

        # Advance past locked files, committing successful deletions in batches.
        key_column = PrivateFileRemoval.key
        after = ""
        while keys := (
            await db.scalars(
                select(key_column).where(key_column > after).order_by(key_column).limit(100)
            )
        ).all():
            await remove_retired(db, get_storage(), keys)
            after = keys[-1]
