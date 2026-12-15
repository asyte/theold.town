"""Signed-in sessions on the admin host (see `app/auth/sessions.py`).

The browser holds a random session token in a cookie; the table holds only its
SHA-256 hash (`token_hash`), so a copy of the database cannot be used to take over
a session. `id` is a separate random UUID, which the account settings page (M1.018)
uses to name a session the user wants to end.

A session ends when it has been idle for `SESSION_IDLE_MINUTES` (measured from
`last_seen_at`), when `expires_at` passes (`SESSION_LIFETIME_HOURS` after sign-in),
on sign-out, or when its user is deleted. Ended and expired rows are deleted; a
daily job removes any that were left (`app.auth.purge_expired_sessions`).

The admin panel shell (`app/admin/shell.py`, M1.021) keeps two things on the
session: the municipality chosen in the switcher (`municipality_id`) and the flash
messages waiting to be shown on the next page (`flashes`).
"""

import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UUIDPrimaryKeyMixin, utc_now

TOKEN_HASH_LENGTH = 32
USER_AGENT_MAX_LENGTH = 100


class UserSession(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "user_session"

    token_hash: Mapped[bytes] = mapped_column(LargeBinary(TOKEN_HASH_LENGTH), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # The address the session was started from. Admin host only, so it may be the
    # full address (docs/privacy-engineering.md).
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    # A short description such as "Firefox on Windows", never the full header.
    user_agent: Mapped[str | None] = mapped_column(String(USER_AGENT_MAX_LENGTH))
    # The municipality chosen in the admin panel's switcher. No foreign key until
    # the municipality table exists (M1.022); a choice the user may no longer open
    # is ignored when read.
    municipality_id: Mapped[uuid.UUID | None] = mapped_column()
    # Messages to show on the next page: a list of {"kind": ..., "text": ...}, or
    # None when there are none.
    flashes: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB)

    def __repr__(self) -> str:
        return f"<UserSession {self.id} user={self.user_id}>"
