"""Allow earlier generic Creative Commons licenses on photos and versions."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "81f76c9edb28"
down_revision: str | Sequence[str] | None = "c79991219d46"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("photograph", "image_asset")
FAMILIES = ("BY", "BY-SA", "BY-ND", "BY-NC", "BY-NC-SA", "BY-NC-ND")
ORIGINAL = ["CC0", *(f"CC-{family}-4.0" for family in FAMILIES)]
EARLIER = [f"CC-{family}-{v}" for v in ("3.0", "2.5", "2.0", "1.0") for family in FAMILIES]


def _replace_checks(codes: list[str]) -> None:
    for table in TABLES:
        op.drop_constraint(op.f(f"ck_{table}_creativecommons"), table, type_="check")
        op.create_check_constraint("creativecommons", table, sa.column("license").in_(codes))


def upgrade() -> None:
    _replace_checks(ORIGINAL + EARLIER)


def _check_downgrade() -> None:
    for name in TABLES:
        table = sa.table(name, sa.column("license"))
        unsupported = sa.select(table.c.license).where(table.c.license.not_in(ORIGINAL)).limit(1)
        if code := op.get_bind().scalar(unsupported):
            raise RuntimeError(f"Cannot downgrade while {name} uses license {code}")


def downgrade() -> None:
    # Offline SQL relies on PostgreSQL validating the restored constraints.
    if not op.get_context().as_sql:
        _check_downgrade()
    _replace_checks(ORIGINAL)
