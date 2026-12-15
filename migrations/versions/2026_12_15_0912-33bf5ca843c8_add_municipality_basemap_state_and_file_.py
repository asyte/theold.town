"""Add municipality basemap state and file retention

Revision ID: 33bf5ca843c8
Revises: 32aaaec6a247
Create Date: 2026-12-15 09:12:51.455635
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "33bf5ca843c8"
down_revision: str | Sequence[str] | None = "32aaaec6a247"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "municipality_tile_file",
        sa.Column("municipality_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.String(length=96), nullable=False),
        sa.Column("delete_after", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["municipality_id"],
            ["municipality.id"],
            name=op.f("fk_municipality_tile_file_municipality_id_municipality"),
        ),
        sa.PrimaryKeyConstraint("municipality_id", "path", name=op.f("pk_municipality_tile_file")),
    )
    op.create_index(
        op.f("ix_municipality_tile_file_delete_after"),
        "municipality_tile_file",
        ["delete_after"],
        unique=False,
    )
    op.add_column("municipality", sa.Column("tiles_path", sa.String(length=96), nullable=True))
    op.add_column("municipality", sa.Column("tiles_build_day", sa.Date(), nullable=True))
    op.add_column(
        "municipality", sa.Column("tiles_started_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("municipality", "tiles_started_at")
    op.drop_column("municipality", "tiles_build_day")
    op.drop_column("municipality", "tiles_path")
    op.drop_index(
        op.f("ix_municipality_tile_file_delete_after"), table_name="municipality_tile_file"
    )
    op.drop_table("municipality_tile_file")
