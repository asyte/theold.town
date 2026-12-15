"""Add the switcher's municipality and the flash messages to user_session (M1.021).

Revision ID: 02b29e684641
Revises: f1ca3cd37c0e
Create Date: 2026-12-14 22:14:27.330751
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "02b29e684641"
down_revision: str | Sequence[str] | None = "f1ca3cd37c0e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # No foreign key on municipality_id until the municipality table exists (M1.022).
    op.add_column("user_session", sa.Column("municipality_id", sa.Uuid(), nullable=True))
    op.add_column(
        "user_session",
        sa.Column("flashes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_session", "flashes")
    op.drop_column("user_session", "municipality_id")
