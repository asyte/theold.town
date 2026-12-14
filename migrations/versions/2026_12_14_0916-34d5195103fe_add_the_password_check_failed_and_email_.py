"""Allow two more security event kinds, from the account settings page (M1.018):
`password_check_failed` (a wrong current password, throttled like a failed sign-in)
and `email_changed`.

Revision ID: 34d5195103fe
Revises: 33317366d06f
Create Date: 2026-12-14 09:16:22.155250
"""

from collections.abc import Sequence

from alembic import op

revision: str = "34d5195103fe"
down_revision: str | Sequence[str] | None = "33317366d06f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = (
    "sign_in_succeeded",
    "sign_in_failed",
    "password_changed",
    "password_reset",
    "sessions_ended",
    "account_created",
    "account_deactivated",
    "account_activated",
)
_AFTER = (*_BEFORE, "password_check_failed", "email_changed")
_NAME = "ck_security_event_kind"


def _set_kinds(kinds: Sequence[str]) -> None:
    op.drop_constraint(op.f(_NAME), "security_event", type_="check")
    values = ", ".join(f"'{kind}'" for kind in kinds)
    op.create_check_constraint(op.f(_NAME), "security_event", f"kind IN ({values})")


def upgrade() -> None:
    _set_kinds(_AFTER)


def downgrade() -> None:
    op.execute(
        "DELETE FROM security_event WHERE kind IN ('password_check_failed', 'email_changed')"
    )
    _set_kinds(_BEFORE)
