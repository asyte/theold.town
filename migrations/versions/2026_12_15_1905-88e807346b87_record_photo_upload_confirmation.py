"""record photo upload confirmation

Revision ID: 88e807346b87
Revises: cdb281acfd0c
Create Date: 2026-12-15 19:05:37.882385
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "88e807346b87"
down_revision: str | Sequence[str] | None = "cdb281acfd0c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("photograph", sa.Column("sharing_confirmed_by", sa.Uuid(), nullable=True))
    op.add_column(
        "photograph", sa.Column("sharing_confirmed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_photograph_sharing_confirmed_by_app_user"),
        "photograph",
        "app_user",
        ["sharing_confirmed_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_photograph_sharing_confirmed_by_app_user"), "photograph", type_="foreignkey"
    )
    op.drop_column("photograph", "sharing_confirmed_at")
    op.drop_column("photograph", "sharing_confirmed_by")
