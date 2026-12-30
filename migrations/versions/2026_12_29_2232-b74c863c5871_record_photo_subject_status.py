"""Record photo subject status.

Revision ID: b74c863c5871
Revises: efca060c1543
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b74c863c5871"
down_revision: str | Sequence[str] | None = "efca060c1543"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "photograph",
        sa.Column("subject_status", sa.String(8), nullable=False, server_default="unknown"),
    )
    op.create_check_constraint(
        "subjectstatus",
        "photograph",
        "subject_status IN ('standing', 'altered', 'gone', 'unknown')",
    )


def downgrade() -> None:
    op.drop_column("photograph", "subject_status")
