"""remember whether the viewing spot follows the camera

Revision ID: a410de6c27eb
Revises: 224a937b70b6
Create Date: 2026-12-18 05:29:52.575208
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a410de6c27eb"
down_revision: str | Sequence[str] | None = "224a937b70b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Old placements recorded no choice. Even identical points may be independent.
    op.add_column(
        "geographic_location",
        sa.Column("same_as_camera", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("geographic_location", "same_as_camera")
