"""Signed-in sessions on the admin host (see `app/auth/sessions.py`).

The browser holds a random session token in a cookie; the table holds only its
SHA-256 hash (`token_hash`), so a copy of the database cannot be used to take over
a session. `id` is a separate random UUID, which the account settings page (M1.018)
uses to name a session the user wants to end.

A session ends when it has been idle for `SESSION_IDLE_MINUTES` (measured from
`last_seen_at`), when `expires_at` passes (`SESSION_LIFETIME_HOURS` after sign-in),
on sign-out, or when its user is deleted. Ended and expired rows are deleted; a
daily job removes any that were left (`app.auth.purge_expired_sessions`).
"""

import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String
from sqlalchemy.dialects.postgresql import INET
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

    def __repr__(self) -> str:
        return f"<UserSession {self.id} user={self.user_id}>"
