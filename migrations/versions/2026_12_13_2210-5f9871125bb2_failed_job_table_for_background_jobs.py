"""Add the failed_job table: background jobs that failed for good (app/jobs/).

Revision ID: 5f9871125bb2
Revises: 75aacb066db5
Create Date: 2026-12-13 22:10:07.388034
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5f9871125bb2"
down_revision: str | Sequence[str] | None = "75aacb066db5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "failed_job",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("task_name", sa.String(length=200), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("args", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("kwargs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_type", sa.String(length=200), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("traceback", sa.Text(), nullable=False),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_failed_job")),
    )
    op.create_index(op.f("ix_failed_job_failed_at"), "failed_job", ["failed_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_failed_job_failed_at"), table_name="failed_job")
    op.drop_table("failed_job")
