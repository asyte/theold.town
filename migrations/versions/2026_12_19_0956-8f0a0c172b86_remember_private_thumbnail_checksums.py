"""remember private thumbnail checksums

Revision ID: 8f0a0c172b86
Revises: a410de6c27eb
Create Date: 2026-12-19 09:56:54.412972
"""

import hashlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.ext.asyncio import AsyncConnection

from app.storage import NotFoundError, get_storage

revision: str = "8f0a0c172b86"
down_revision: str | Sequence[str] | None = "a410de6c27eb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


async def _backfill(connection: AsyncConnection) -> None:
    # Private names contain only IDs. Hash the saved WebP, since encoding it
    # again with a different libvips version could produce different bytes.
    # asyncpg's streaming result can leave a portal open until commit, blocking
    # later ALTER TABLEs in the same upgrade. Close this cursor explicitly.
    versions = sa.text("""
        DECLARE thumbnail_versions NO SCROLL CURSOR FOR
        SELECT a.id, a.photograph_id, m.storage_key, move.source
        FROM image_asset AS a
        JOIN photograph AS p ON p.id = a.photograph_id
        JOIN municipality AS m ON m.id = p.municipality_id
        LEFT JOIN photo_move AS move ON move.photograph_id = p.id
        WHERE a.kind IN ('restored', 'colorized')
    """)
    update = sa.text("UPDATE image_asset SET thumbnail_checksum = :digest WHERE id = :id")
    await connection.execute(versions)
    while rows := (await connection.execute(sa.text("FETCH 100 FROM thumbnail_versions"))).all():
        for row in rows:
            key = f"thumbs/{row.photograph_id}/{row.id}.webp"
            # A draft move may have copied only some of the private files.
            for namespace in (row.storage_key, row.source):
                if namespace is None:
                    continue
                try:
                    data = await get_storage().namespace(namespace).get(key)
                except NotFoundError:
                    continue
                await connection.execute(
                    update, {"id": row.id, "digest": hashlib.sha256(data).hexdigest()}
                )
                break
    await connection.execute(sa.text("CLOSE thumbnail_versions"))


def upgrade() -> None:
    op.add_column("image_asset", sa.Column("thumbnail_checksum", sa.String(64), nullable=True))
    if not op.get_context().as_sql:
        op.run_async(_backfill)


def downgrade() -> None:
    op.drop_column("image_asset", "thumbnail_checksum")
