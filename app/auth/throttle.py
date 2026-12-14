"""Slowing down repeated failed sign-ins (docs/design.md, Security: Accounts).

Failures are counted from the security events (`app/models/security_event.py`) in
two ways, and the longer of the two waits applies:

- **Per email** (`EMAIL_LIMIT`): failures for the email typed, since the last
  successful sign-in with it, within `WINDOW`. Counted under the email's key
  whether or not it has an account, so the throttle does not tell whether one
  exists. A successful sign-in, or a password reset from the recovery CLI, starts
  the count again (`RESTART_KINDS`).
- **Per address** (`IP_LIMIT`): failures from the client's IP address within
  `WINDOW`, whatever the email. This slows down one machine trying many emails. A
  success does not start this count again, so one working account cannot be used
  to clear it; it allows more failures, since several people may share an office's
  address.

After `free` failures each further attempt has to wait `2 ** (failures - free + 1)`
seconds after the last failure (2, 4, 8, ...), up to `max_wait`. An attempt made
while waiting is refused without checking the password, and is not counted.

Nothing is ever locked: a hard lockout would let anyone block the admin from
signing in by typing their email wrongly enough times. The waits stay short enough
for the real owner to get in.

Concurrent attempts are taken one at a time for each email and address
(`hold`, a PostgreSQL advisory lock until the transaction ends), so firing many at
once cannot slip past the count.

Emailed password-reset links (M5.003) use the same throttle with only the address:
add their failure kind to `FAILURE_KINDS` and call `hold` and `wait_seconds` with
`email_key=None`.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import utc_now
from app.models.security_event import SecurityEvent, SecurityEventKind

WINDOW = timedelta(hours=24)
"""Failures older than this are no longer counted."""

FAILURE_KINDS = frozenset(
    {SecurityEventKind.SIGN_IN_FAILED, SecurityEventKind.PASSWORD_CHECK_FAILED}
)
"""The events that count as failed attempts. A wrong current password on the account
settings page (`app/admin/account.py`) counts against the account's email like a
failed sign-in, so a stolen session cannot be used to guess the password."""

RESTART_KINDS = frozenset({SecurityEventKind.SIGN_IN_SUCCEEDED, SecurityEventKind.PASSWORD_RESET})
"""The events, with an email key, that start the per-email count again. A password
reset from the recovery CLI (`app/cli.py`) is recorded with the account's email key,
so a locked-out admin can sign in with the new password at once."""

Address = IPv4Address | IPv6Address


@dataclass(frozen=True)
class Limit:
    free: int
    """Failures allowed before any wait."""
    max_wait: int
    """The longest wait, in seconds."""

    def wait_after(self, failures: int) -> int:
        """Seconds to wait after the last of `failures` failures."""
        if failures < self.free:
            return 0
        exponent = failures - self.free + 1
        if exponent >= self.max_wait.bit_length():
            return self.max_wait
        return min(1 << exponent, self.max_wait)


EMAIL_LIMIT = Limit(free=5, max_wait=15 * 60)
IP_LIMIT = Limit(free=20, max_wait=15 * 60)


def _lock_id(kind: bytes, value: bytes) -> int:
    """A signed 64-bit advisory lock ID for one email key or address."""
    digest = hashlib.sha256(b"sign-in-throttle\x00" + kind + b"\x00" + value).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def hold(db: AsyncSession, *, email_key: bytes | None, ip: Address | None) -> None:
    """Wait for other attempts with this email or from this address to finish, then
    hold them off until `db`'s transaction ends (commit or rollback)."""
    ids = []
    if email_key is not None:
        ids.append(_lock_id(b"email", email_key))
    if ip is not None:
        ids.append(_lock_id(b"ip", ip.packed))
    # Always in the same order, so two attempts cannot each wait for the other.
    for lock_id in sorted(set(ids)):
        await db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock_id})


async def _failures(
    db: AsyncSession, match: ColumnElement[bool], since: datetime
) -> tuple[int, datetime | None]:
    """How many failures match, after `since`, and when the last one was."""
    row = (
        await db.execute(
            select(func.count(), func.max(SecurityEvent.occurred_at)).where(
                match,
                SecurityEvent.kind.in_(FAILURE_KINDS),
                SecurityEvent.occurred_at > since,
            )
        )
    ).one()
    return int(row[0]), row[1]


def _remaining(limit: Limit, failures: int, last: datetime | None, now: datetime) -> float:
    if last is None:
        return 0
    wait = limit.wait_after(failures)
    return (last + timedelta(seconds=wait) - now).total_seconds() if wait else 0


async def wait_seconds(
    db: AsyncSession,
    *,
    email_key: bytes | None,
    ip: Address | None,
    now: datetime | None = None,
) -> int:
    """Seconds before another attempt with this email or from this address may be
    made; 0 if it may be made now."""
    now = now or utc_now()
    window_start = now - WINDOW
    remaining = 0.0

    if email_key is not None:
        last_success = await db.scalar(
            select(func.max(SecurityEvent.occurred_at)).where(
                SecurityEvent.email_key == email_key,
                SecurityEvent.kind.in_(RESTART_KINDS),
            )
        )
        since = max(window_start, last_success) if last_success else window_start
        count, last = await _failures(db, SecurityEvent.email_key == email_key, since)
        remaining = max(remaining, _remaining(EMAIL_LIMIT, count, last, now))

    if ip is not None:
        count, last = await _failures(db, SecurityEvent.ip == ip, window_start)
        remaining = max(remaining, _remaining(IP_LIMIT, count, last, now))

    return max(0, math.ceil(remaining))
