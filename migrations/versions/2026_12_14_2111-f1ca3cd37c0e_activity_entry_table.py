"""Add the activity_entry table: the content activity log (app/models/activity.py, M1.020).

Revision ID: f1ca3cd37c0e
Revises: 34d5195103fe
Create Date: 2026-12-14 21:11:23.337650
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f1ca3cd37c0e"
down_revision: str | Sequence[str] | None = "34d5195103fe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "activity_entry",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("municipality_id", sa.Uuid(), nullable=True),
        sa.Column(
            "action",
            sa.Enum(
                "created",
                "updated",
                "uploaded",
                "published",
                "unpublished",
                "archived",
                "deleted",
                "flag_decided",
                name="activityaction",
                native_enum=False,
                length=30,
            ),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "action IN ('created', 'updated', 'uploaded', 'published', 'unpublished', "
            "'archived', 'deleted', 'flag_decided')",
            name=op.f("ck_activity_entry_action"),
        ),
        sa.CheckConstraint(
            "length(entity_type) > 0", name=op.f("ck_activity_entry_entity_type_not_empty")
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["app_user.id"],
            name=op.f("fk_activity_entry_actor_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_entry")),
    )
    op.create_index(
        op.f("ix_activity_entry_actor_id"), "activity_entry", ["actor_id"], unique=False
    )
    op.create_index(
        op.f("ix_activity_entry_created_at"), "activity_entry", ["created_at"], unique=False
    )
    op.create_index(
        "ix_activity_entry_entity_type_entity_id",
        "activity_entry",
        ["entity_type", "entity_id"],
        unique=False,
    )
    op.create_index(
        "ix_activity_entry_municipality_id_created_at",
        "activity_entry",
        ["municipality_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_activity_entry_municipality_id_created_at", table_name="activity_entry")
    op.drop_index("ix_activity_entry_entity_type_entity_id", table_name="activity_entry")
    op.drop_index(op.f("ix_activity_entry_created_at"), table_name="activity_entry")
    op.drop_index(op.f("ix_activity_entry_actor_id"), table_name="activity_entry")
    op.drop_table("activity_entry")
