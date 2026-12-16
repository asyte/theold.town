"""track web image copies

Revision ID: 857f213b3c69
Revises: 88e807346b87
Create Date: 2026-12-15 19:47:07.159308
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "857f213b3c69"
down_revision: str | Sequence[str] | None = "88e807346b87"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "image_asset",
        sa.Column("derivative_keys", postgresql.JSONB(), nullable=False, server_default="{}"),
    )
    op.create_table(
        "web_file_set",
        sa.Column("asset_id", sa.Uuid(), primary_key=True),
        sa.Column("namespace", sa.String(), nullable=False),
        sa.Column("paths", postgresql.ARRAY(sa.String()), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("web_file_set")
    op.drop_column("image_asset", "derivative_keys")
