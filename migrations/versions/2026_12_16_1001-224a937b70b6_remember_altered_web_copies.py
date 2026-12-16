"""remember altered web copies after public files are removed

Revision ID: 224a937b70b6
Revises: 59a756dc1fe3
Create Date: 2026-12-16 10:01:30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "224a937b70b6"
down_revision: str | Sequence[str] | None = "59a756dc1fe3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "image_asset",
        sa.Column(
            "web_checksums", postgresql.ARRAY(sa.String(64)), nullable=False, server_default="{}"
        ),
    )
    # Older names contain 24 hex digits of SHA-256. Include files still being
    # published or retired, even when they no longer have a public link.
    op.execute(
        """
        UPDATE image_asset AS asset
        SET web_checksums = ARRAY(
            SELECT DISTINCT parts[1]
            FROM (
                SELECT value FROM jsonb_each_text(asset.derivative_keys)
                UNION ALL
                SELECT unnest(paths) FROM web_file_set WHERE asset_id = asset.id
            ) AS files(path)
            CROSS JOIN LATERAL regexp_matches(path, '-([0-9a-f]{24})[.](webp|jpg)$') AS m(parts)
        )
        WHERE asset.kind IN ('restored', 'colorized')
        """
    )


def downgrade() -> None:
    op.drop_column("image_asset", "web_checksums")
