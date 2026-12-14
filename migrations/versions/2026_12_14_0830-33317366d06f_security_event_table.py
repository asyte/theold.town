"""Add the security_event table: sign-ins and account changes, which sign-in
throttling counts (app/models/security_event.py).

Revision ID: 33317366d06f
Revises: 333690df1c96
Create Date: 2026-12-14 08:30:06.070581
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "33317366d06f"
down_revision: str | Sequence[str] | None = "333690df1c96"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "security_event",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "sign_in_succeeded",
                "sign_in_failed",
                "password_changed",
                "password_reset",
                "sessions_ended",
                "account_created",
                "account_deactivated",
                "account_activated",
                name="securityeventkind",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column(
            "source",
            sa.Enum("web", "cli", name="securityeventsource", native_enum=False, length=10),
            nullable=False,
        ),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("email_key", sa.LargeBinary(length=32), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('sign_in_succeeded', 'sign_in_failed', 'password_changed', "
            "'password_reset', 'sessions_ended', 'account_created', "
            "'account_deactivated', 'account_activated')",
            name=op.f("ck_security_event_kind"),
        ),
        sa.CheckConstraint("source IN ('web', 'cli')", name=op.f("ck_security_event_source")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name=op.f("fk_security_event_user_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_security_event")),
    )
    op.create_index(
        "ix_security_event_email_key_occurred_at",
        "security_event",
        ["email_key", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_security_event_ip_occurred_at", "security_event", ["ip", "occurred_at"], unique=False
    )
    op.create_index(
        op.f("ix_security_event_occurred_at"), "security_event", ["occurred_at"], unique=False
    )
    op.create_index(op.f("ix_security_event_user_id"), "security_event", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_security_event_user_id"), table_name="security_event")
    op.drop_index(op.f("ix_security_event_occurred_at"), table_name="security_event")
    op.drop_index("ix_security_event_ip_occurred_at", table_name="security_event")
    op.drop_index("ix_security_event_email_key_occurred_at", table_name="security_event")
    op.drop_table("security_event")
