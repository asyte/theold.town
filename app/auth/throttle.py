"""Slowing down repeated failed sign-ins (docs/design.md, Security: Accounts).

The throttle counts failures recorded in security events (`app/models/security_event.py`).
Each limit has its own count. The longest wait applies.

- **Per email** (`EMAIL_LIMIT`): failures for the email typed, since the last
  successful sign-in with it, within `WINDOW`. Counted under the email's key
  whether or not it has an account, so the throttle does not tell whether one
  exists. A successful sign-in, or a password reset from the recovery CLI, starts
  the count again (`RESTART_KINDS`).
- **Per account** (current-password checks only): the same limit and restart
  rules, using the signed-in user's ID so the count survives email changes.
  Public sign-in never needs to look up an account to decide the wait.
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

Concurrent attempts are taken one at a time for each email, account and address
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
from uuid import UUID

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
settings page (`app/admin/account.py`) counts alongside failed sign-ins."""

RESTART_KINDS = frozenset({SecurityEventKind.SIGN_IN_SUCCEEDED, SecurityEventKind.PASSWORD_RESET})
"""The events that restart the per-email and per-account counts. A password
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
    """A signed 64-bit advisory lock ID for one email key, account or address."""
    digest = hashlib.sha256(b"sign-in-throttle\x00" + kind + b"\x00" + value).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def hold(
    db: AsyncSession, *, email_key: bytes | None, ip: Address | None, user_id: UUID | None = None
) -> None:
    """Serialize attempts sharing an email, account or address until commit or rollback."""
    ids = []
    if email_key is not None:
        ids.append(_lock_id(b"email", email_key))
    if user_id is not None:
        ids.append(_lock_id(b"user", user_id.bytes))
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
    user_id: UUID | None = None,
    now: datetime | None = None,
) -> int:
    """Seconds until all applicable limits allow another attempt."""
    now = now or utc_now()
    window_start = now - WINDOW
    remaining = 0.0

    matches: list[ColumnElement[bool]] = []
    if email_key is not None:
        matches.append(SecurityEvent.email_key == email_key)
    if user_id is not None:
        matches.append(SecurityEvent.user_id == user_id)

    for match in matches:
        last_success = await db.scalar(
            select(func.max(SecurityEvent.occurred_at)).where(
                match,
                SecurityEvent.kind.in_(RESTART_KINDS),
            )
        )
        since = max(window_start, last_success) if last_success else window_start
        count, last = await _failures(db, match, since)
        remaining = max(remaining, _remaining(EMAIL_LIMIT, count, last, now))

    if ip is not None:
        count, last = await _failures(db, SecurityEvent.ip == ip, window_start)
        remaining = max(remaining, _remaining(IP_LIMIT, count, last, now))

    return max(0, math.ceil(remaining))
