"""Remove private photo files only after the edit retiring them commits."""

import logging
from collections.abc import Iterable

from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.photo import PrivateFileRemoval
from app.storage import NamespaceStorage, Storage

logger = logging.getLogger(__name__)


def retire(db: AsyncSession, files: NamespaceStorage, *paths: str) -> list[str]:
    """Record the exact location before a document or version disappears."""
    keys = [files.key(path) for path in paths]
    db.add_all(PrivateFileRemoval(key=key) for key in keys)
    return keys


async def discard(storage: Storage, keys: Iterable[str]) -> list[str]:
    """Try every file, even if another is still open or storage is unavailable."""
    removed = []
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # Local or S3 backend, including transport errors.
            logger.exception("Could not remove private file %s", key)
        else:
            removed.append(key)
    return removed


async def remove_retired(db: AsyncSession, storage: Storage, keys: Iterable[str]) -> None:
    """Run after commit or during reconciliation. Uploads never reuse these UUIDs,
    and deleting an absent file succeeds, so concurrent attempts are safe.
    """
    removed = await discard(storage, keys)
    if not removed:
        return
    try:
        await db.execute(delete(PrivateFileRemoval).where(PrivateFileRemoval.key.in_(removed)))
        await db.commit()
    except SQLAlchemyError:
        # The edit already succeeded. A later pass can confirm the files are gone.
        logger.exception("Could not clear completed private file removals")
        await db.rollback()
