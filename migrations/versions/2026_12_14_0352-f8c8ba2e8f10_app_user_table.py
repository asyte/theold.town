"""Add the app_user table: the admin and representatives (app/models/user.py).

The foreign key from municipality_id to the municipality table comes with that
table (M1.022).

Revision ID: f8c8ba2e8f10
Revises: 5f9871125bb2
Create Date: 2026-12-14 03:52:58.868864
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f8c8ba2e8f10"
down_revision: str | Sequence[str] | None = "5f9871125bb2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column(
            "role",
            sa.Enum("admin", "representative", name="userrole", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("municipality_id", sa.Uuid(), nullable=True),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_sign_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(role = 'representative') = (municipality_id IS NOT NULL)",
            name=op.f("ck_app_user_municipality_matches_role"),
        ),
        sa.CheckConstraint("role IN ('admin', 'representative')", name=op.f("ck_app_user_role")),
        sa.CheckConstraint("length(email) > 0", name=op.f("ck_app_user_email_not_empty")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_user")),
    )
    op.create_index(
        op.f("ix_app_user_municipality_id"), "app_user", ["municipality_id"], unique=False
    )
    op.create_index(
        "uq_app_user_email_lower", "app_user", [sa.literal_column("lower(email)")], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_app_user_email_lower", table_name="app_user")
    op.drop_index(op.f("ix_app_user_municipality_id"), table_name="app_user")
    op.drop_table("app_user")
