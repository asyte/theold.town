"""track draft photo moves and incomplete permissions

Revision ID: b0503c6eb9b9
Revises: 857f213b3c69
Create Date: 2026-12-15 20:18:58.068161
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b0503c6eb9b9"
down_revision: str | Sequence[str] | None = "857f213b3c69"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "photo_move",
        sa.Column("photograph_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["photograph_id"],
            ["photograph.id"],
            name=op.f("fk_photo_move_photograph_id_photograph"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("photograph_id", name=op.f("pk_photo_move")),
    )
    op.alter_column("use_permission", "basis", existing_type=sa.VARCHAR(length=21), nullable=True)


def downgrade() -> None:
    # Refuse to strand private files if a worker has not finished a transfer.
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM photo_move)")):
        raise RuntimeError("Finish pending photo moves before downgrading")
    op.alter_column("use_permission", "basis", existing_type=sa.VARCHAR(length=21), nullable=False)
    op.drop_table("photo_move")
