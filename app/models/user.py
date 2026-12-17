"""People who sign in to the admin panel: the admin and representatives.

The public sites have no accounts. Phase 1 has one admin; representatives arrive
in phase 3 (M5.001), but the table already holds them so no later migration has
to reshape it.

The table is `app_user`, since `user` is a reserved word in PostgreSQL.

Email addresses are stored as typed and are unique ignoring case (a unique index
on `lower(email)`). Look a user up with `User.email_is(address)`, never by
comparing `User.email` directly.
"""

import enum
import re
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ColumnElement,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, TimestampMixin, UUIDPrimaryKeyMixin

EMAIL_MAX_LENGTH = 254
"""The longest usable email address (RFC 5321 path limit less the angle brackets)."""

DISPLAY_NAME_MAX_LENGTH = 100

# Match the sign-in form's HTML email input, with our additional requirement
# of a dot in the domain. Each domain label is 1-63 ASCII characters.
_LOCAL_PART = r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+"
_DOMAIN_LABEL = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
_EMAIL_PATTERN = re.compile(rf"{_LOCAL_PART}@{_DOMAIN_LABEL}(?:\.{_DOMAIN_LABEL})+")


def looks_like_email(address: str) -> bool:
    """Whether `address` has the shape of an email address (no check that it works)."""
    return len(address) <= EMAIL_MAX_LENGTH and _EMAIL_PATTERN.fullmatch(address) is not None


class UserRole(enum.StrEnum):
    ADMIN = "admin"
    REPRESENTATIVE = "representative"


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "app_user"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'representative')", name="role"),
        # A representative belongs to exactly one municipality; the admin to none.
        CheckConstraint(
            "(role = 'representative') = (municipality_id IS NOT NULL)",
            name="municipality_matches_role",
        ),
        CheckConstraint("length(email) > 0", name="email_not_empty"),
    )

    # Never copied into the activity log (app/activity.py).
    __activity_exclude__ = frozenset({"password_hash"})

    email: Mapped[str] = mapped_column(String(EMAIL_MAX_LENGTH))
    display_name: Mapped[str] = mapped_column(String(DISPLAY_NAME_MAX_LENGTH))
    role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            native_enum=False,
            create_constraint=False,  # the named check constraint above
            length=20,
            values_callable=lambda roles: [role.value for role in roles],
        )
    )
    # No ON DELETE: municipalities are archived, not deleted.
    municipality_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("municipality.id"), index=True
    )
    # Argon2id (M1.015). NULL until an invited representative sets a password
    # (M5.001); a user without one cannot sign in.
    password_hash: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @staticmethod
    def email_is(address: str) -> ColumnElement[bool]:
        """A filter matching the user with this email address, ignoring case.

        Uses the `lower(email)` index: `select(User).where(User.email_is(address))`.
        """
        # Let PostgreSQL fold both sides, including legacy non-ASCII addresses
        # being looked up for recovery. Python may fold them differently.
        return func.lower(User.email) == func.lower(address)

    def __repr__(self) -> str:
        # No email or name: reprs end up in logs.
        return f"<User {self.id} {self.role}>"


Index("uq_app_user_email_lower", func.lower(User.email), unique=True)
