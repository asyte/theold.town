"""remember municipality tile rebuilds across retries

Revision ID: efca060c1543
Revises: 0ef27ba2718f
Create Date: 2026-12-25 08:08:04.479040
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "efca060c1543"
down_revision: str | Sequence[str] | None = "0ef27ba2718f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "municipality",
        sa.Column("tiles_rebuilding", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    # Older workers overwrote pending/ready when claiming a job. An area edit
    # logged since the active map was generated still needs a rebuild.
    op.execute("""
        UPDATE municipality AS m SET tiles_rebuilding = true
        WHERE m.tiles_status IN ('running', 'failed')
          AND (m.tiles_build_day IS NULL OR EXISTS (
              SELECT 1 FROM activity_entry AS a
              WHERE a.entity_type = 'municipality' AND a.entity_id = m.id
                AND a.created_at > m.tiles_generated_at AND a.after ? 'tile_areas'
          ))
    """)


def downgrade() -> None:
    op.drop_column("municipality", "tiles_rebuilding")
