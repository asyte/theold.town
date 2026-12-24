"""store missing activity snapshots as SQL NULL

Revision ID: 0ef27ba2718f
Revises: 81e2a2efcf13
Create Date: 2026-12-24 02:58:51.597606
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0ef27ba2718f"
down_revision: str | Sequence[str] | None = "81e2a2efcf13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE activity_entry SET before = NULL WHERE before = 'null'::jsonb")
    op.execute("UPDATE activity_entry SET after = NULL WHERE after = 'null'::jsonb")


def downgrade() -> None:
    # The old app also reads SQL NULL as None. We can't distinguish repaired
    # rows from snapshots that were already SQL NULL.
    pass
