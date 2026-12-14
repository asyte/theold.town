"""Security events on the admin host and from the recovery CLI (`app/auth/security_events.py`).

One row per event: sign-ins that succeeded or failed, passwords changed or reset,
current passwords refused on the account settings page, email addresses changed,
sessions ended, accounts created, deactivated or activated. Sign-in throttling
(`app/auth/throttle.py`) counts the failures here, so its state survives restarts
and is backed up with the rest of the database.

- `user_id`: the account, when there is one. A failed sign-in for an email with no
  account has none. Kept (set to NULL) if the account is deleted.
- `email_key`: for sign-ins, refused current passwords and CLI password resets
  only, an HMAC of the email typed or the account's (lower-cased, keyed with
  `SECRET_KEY`), never the email itself. Throttling counts failures per email with
  it, whether or not the email has an account, so the throttle does not tell
  whether one exists. Changing `SECRET_KEY` resets those counts.
- `ip`: the full address the request came from. Admin host only, so it may be kept
  (docs/privacy-engineering.md); NULL for the CLI.
- `source`: `web` or `cli`.

Rows are deleted after `SECURITY_EVENT_RETENTION_DAYS` by a daily job
(`app.auth.purge_old_security_events`).
"""

import enum
import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Index, LargeBinary
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UUIDPrimaryKeyMixin, utc_now

EMAIL_KEY_LENGTH = 32


class SecurityEventKind(enum.StrEnum):
    SIGN_IN_SUCCEEDED = "sign_in_succeeded"
    SIGN_IN_FAILED = "sign_in_failed"
    PASSWORD_CHANGED = "password_changed"  # noqa: S105 (by the user, M1.018)
    PASSWORD_RESET = "password_reset"  # noqa: S105 (CLI M1.019, or emailed link M5.003)
    SESSIONS_ENDED = "sessions_ended"  # other than signing out (M1.018, M1.019)
    # A wrong current password on the account settings page (M1.018); throttled
    # like a failed sign-in.
    PASSWORD_CHECK_FAILED = "password_check_failed"  # noqa: S105
    EMAIL_CHANGED = "email_changed"  # by the user, on the account settings page (M1.018)
    ACCOUNT_CREATED = "account_created"
    ACCOUNT_DEACTIVATED = "account_deactivated"
    ACCOUNT_ACTIVATED = "account_activated"


class SecurityEventSource(enum.StrEnum):
    WEB = "web"
    CLI = "cli"


def _values(kind: type[enum.StrEnum]) -> list[str]:
    return [member.value for member in kind]


def _in(column: str, kind: type[enum.StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in _values(kind))})"


class SecurityEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "security_event"
    __table_args__ = (
        CheckConstraint(_in("kind", SecurityEventKind), name="kind"),
        CheckConstraint(_in("source", SecurityEventSource), name="source"),
        # What throttling asks: the recent failures for one email, or from one address.
        Index("ix_security_event_email_key_occurred_at", "email_key", "occurred_at"),
        Index("ix_security_event_ip_occurred_at", "ip", "occurred_at"),
    )

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
    kind: Mapped[SecurityEventKind] = mapped_column(
        Enum(
            SecurityEventKind,
            native_enum=False,
            create_constraint=False,  # the named check constraint above
            length=40,
            values_callable=_values,
        )
    )
    source: Mapped[SecurityEventSource] = mapped_column(
        Enum(
            SecurityEventSource,
            native_enum=False,
            create_constraint=False,
            length=10,
            values_callable=_values,
        )
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), index=True
    )
    email_key: Mapped[bytes | None] = mapped_column(LargeBinary(EMAIL_KEY_LENGTH))
    ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)

    def __repr__(self) -> str:
        return f"<SecurityEvent {self.kind} user={self.user_id}>"
