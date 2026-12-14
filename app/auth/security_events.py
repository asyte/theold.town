"""Writing security events (`app/models/security_event.py`) and deleting old ones.

    await record_event(db, SecurityEventKind.PASSWORD_CHANGED, user=user, request=request)

`record_event` adds the row to the caller's session; the caller commits, so the
event is saved with the change it describes, or not at all. A request gives the
client's IP address and `source=web`; without one (the CLI) there is no address
and the source is `cli`.

Events that change an account (`OWNER_NOTIFIED`) are also passed to
`notify_owner`, which will email the account's owner once email sending exists
(M3.004). Until then it does nothing.
"""

import hashlib
import hmac
import ipaddress
import logging
from datetime import timedelta
from ipaddress import IPv4Address, IPv6Address

from fastapi import Request
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import utc_now
from app.models.security_event import SecurityEvent, SecurityEventKind, SecurityEventSource
from app.models.user import User

logger = logging.getLogger("app.auth")

SECURITY_EVENT_RETENTION_DAYS = 90
"""Events are kept as long as the logs (docs/privacy-engineering.md), long enough to
look into a break-in noticed weeks later."""

OWNER_NOTIFIED = frozenset(
    {
        SecurityEventKind.PASSWORD_CHANGED,
        SecurityEventKind.PASSWORD_RESET,
        SecurityEventKind.SESSIONS_ENDED,
        SecurityEventKind.EMAIL_CHANGED,
        SecurityEventKind.ACCOUNT_DEACTIVATED,
        SecurityEventKind.ACCOUNT_ACTIVATED,
    }
)
"""Changes the account's owner is told about by email (M3.004), so a change they did
not make does not go unnoticed."""


def email_key(email: str, settings: Settings) -> bytes:
    """The key failed sign-ins for `email` are counted under: an HMAC of the email,
    lower-cased, keyed with `SECRET_KEY`. The email itself is never stored."""
    key = settings.secret_key.get_secret_value().encode()
    message = b"sign-in-email\x00" + email.strip().lower().encode()
    return hmac.new(key, message, hashlib.sha256).digest()


def client_ip(request: Request) -> IPv4Address | IPv6Address | None:
    """The client's address (behind nginx, the visitor's: `app/proxy.py`)."""
    host = request.client.host if request.client else None
    try:
        return ipaddress.ip_address(host) if host else None
    except ValueError:
        return None


async def record_event(
    db: AsyncSession,
    kind: SecurityEventKind,
    *,
    user: User | None = None,
    request: Request | None = None,
    email: str | None = None,
    settings: Settings | None = None,
) -> SecurityEvent:
    """Add a security event to `db`; the caller commits.

    `email` (a sign-in's, with `settings` for its key) lets throttling count the
    event against the email typed.
    """
    key = None
    if email is not None:
        if settings is None:
            raise ValueError("an email needs the settings to make its key")
        key = email_key(email, settings)
    event = SecurityEvent(
        occurred_at=utc_now(),
        kind=kind,
        source=SecurityEventSource.WEB if request is not None else SecurityEventSource.CLI,
        user_id=user.id if user is not None else None,
        email_key=key,
        ip=client_ip(request) if request is not None else None,
    )
    db.add(event)
    if kind in OWNER_NOTIFIED and user is not None:
        await notify_owner(user, event)
    return event


async def notify_owner(user: User, event: SecurityEvent) -> None:
    """Tell `user` that `event` happened to their account.

    M3.004: email them here (queue the email job, which sends after the commit),
    saying what changed, when, and what to do if it was not them. For
    `EMAIL_CHANGED`, write to the old address as well as the new one: `user.email`
    is already the new one, so the caller will need to pass the old one in.
    """
    logger.debug("No email sent for %s on user %s: email is not set up", event.kind, user.id)


async def purge_old_events(
    db: AsyncSession, older_than_days: int = SECURITY_EVENT_RETENTION_DAYS
) -> int:
    """Delete events older than `older_than_days`; how many were deleted."""
    cutoff = utc_now() - timedelta(days=older_than_days)
    result = await db.execute(delete(SecurityEvent).where(SecurityEvent.occurred_at < cutoff))
    await db.commit()
    return int(result.rowcount)  # type: ignore[attr-defined]
