"""Add the subdomain_redirect table (M1.023): a renamed published municipality's old
subdomains, redirected to its current one until they expire.

Revision ID: 645a1e8169ee
Revises: 5d684e9364e9
Create Date: 2026-12-15 02:29:04.637754
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "645a1e8169ee"
down_revision: str | Sequence[str] | None = "5d684e9364e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "subdomain_redirect",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("subdomain", sa.String(length=63), nullable=False),
        sa.Column("municipality_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["municipality_id"],
            ["municipality.id"],
            name=op.f("fk_subdomain_redirect_municipality_id_municipality"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subdomain_redirect")),
        sa.UniqueConstraint("subdomain", name=op.f("uq_subdomain_redirect_subdomain")),
    )
    op.create_index(
        op.f("ix_subdomain_redirect_municipality_id"),
        "subdomain_redirect",
        ["municipality_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_subdomain_redirect_municipality_id"), table_name="subdomain_redirect")
    op.drop_table("subdomain_redirect")
