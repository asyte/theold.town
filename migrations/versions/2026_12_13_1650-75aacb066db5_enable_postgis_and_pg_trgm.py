"""Enable the postgis and pg_trgm extensions.

PostGIS can only be enabled by a superuser, so `scripts/dev-db-setup.py` (or the
server setup) normally enables both before the first migration, and `IF NOT EXISTS`
makes this a no-op. The downgrade drops only the extensions the app's own role
owns, which are the ones this migration created; it leaves the superuser's alone.

Revision ID: 75aacb066db5
Revises:
Create Date: 2026-12-13 16:50:26.581458
"""

from collections.abc import Sequence

from alembic import op

revision: str = "75aacb066db5"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXTENSIONS = ("postgis", "pg_trgm")


def upgrade() -> None:
    for name in EXTENSIONS:
        op.execute(f"CREATE EXTENSION IF NOT EXISTS {name}")


def downgrade() -> None:
    for name in reversed(EXTENSIONS):
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM pg_extension
                    WHERE extname = '{name}' AND extowner = current_user::regrole
                ) THEN
                    DROP EXTENSION {name};
                END IF;
            END
            $$
            """  # noqa: S608 (name is one of EXTENSIONS)
        )
