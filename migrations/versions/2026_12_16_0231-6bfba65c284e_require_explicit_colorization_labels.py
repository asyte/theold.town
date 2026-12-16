"""require explicit colorization labels

Revision ID: 6bfba65c284e
Revises: b0503c6eb9b9
Create Date: 2026-12-16 02:31:06.679743
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6bfba65c284e"
down_revision: str | Sequence[str] | None = "b0503c6eb9b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "image_asset",
        "is_ai_generated",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )
    # The old default did not establish that an editor chose a label.
    op.execute(
        "UPDATE image_asset SET is_ai_generated = NULL "
        "WHERE kind = 'colorized' AND NOT is_ai_generated"
    )


def downgrade() -> None:
    op.execute("UPDATE image_asset SET is_ai_generated = false WHERE is_ai_generated IS NULL")
    op.alter_column(
        "image_asset",
        "is_ai_generated",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.false(),
    )
