"""track pending private file removals

Revision ID: 81e2a2efcf13
Revises: 8f0a0c172b86
Create Date: 2026-12-19 19:11:53.423178
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "81e2a2efcf13"
down_revision: str | Sequence[str] | None = "8f0a0c172b86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "private_file_removal",
        sa.Column("key", sa.String(512), primary_key=True),
        sa.CheckConstraint("key ~ '^[^/]+/(originals|thumbs|permissions)/'", name="private_folder"),
    )


def downgrade() -> None:
    op.drop_table("private_file_removal")
