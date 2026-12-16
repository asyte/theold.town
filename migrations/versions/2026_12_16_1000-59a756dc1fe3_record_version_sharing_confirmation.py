"""record version sharing confirmation and stored image checksums

Revision ID: 59a756dc1fe3
Revises: 6bfba65c284e
Create Date: 2026-12-16 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "59a756dc1fe3"
down_revision: str | Sequence[str] | None = "6bfba65c284e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("image_asset", sa.Column("stored_checksum", sa.String(64), nullable=True))
    op.add_column("image_asset", sa.Column("sharing_confirmed_by", sa.Uuid(), nullable=True))
    op.add_column(
        "image_asset", sa.Column("sharing_confirmed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_image_asset_sharing_confirmed_by_app_user"),
        "image_asset",
        "app_user",
        ["sharing_confirmed_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_column("image_asset", "stored_checksum")
    op.drop_constraint(
        op.f("fk_image_asset_sharing_confirmed_by_app_user"), "image_asset", type_="foreignkey"
    )
    op.drop_column("image_asset", "sharing_confirmed_at")
    op.drop_column("image_asset", "sharing_confirmed_by")
