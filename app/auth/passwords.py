"""Password hashing with Argon2id (argon2-cffi).

    hashed = await hash_password("correct horse battery staple")
    result = await verify_password(user.password_hash, submitted)

The parameters are OWASP's first recommendation for Argon2id: 19 MiB of memory,
2 iterations, 1 lane. Each hash records its own parameters, so raising them later
leaves old hashes working: `verify_password` reports `needs_rehash` and sign-in
stores a new hash with the current parameters.

Hashing takes tens of milliseconds of CPU, so the async functions run it in a worker
thread rather than holding up the event loop.

`verify_password(None, ...)` checks the password against a dummy hash and fails.
Sign-in uses it for an unknown email or an account without a password, so those
take as long as a wrong password and cannot be told apart by timing.
"""

import secrets
from dataclasses import dataclass
from functools import cache

from anyio import to_thread
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

TIME_COST = 2
MEMORY_COST = 19 * 1024  # KiB
PARALLELISM = 1

hasher = PasswordHasher(
    time_cost=TIME_COST,
    memory_cost=MEMORY_COST,
    parallelism=PARALLELISM,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


@dataclass(frozen=True)
class Verification:
    ok: bool
    needs_rehash: bool = False
    """The password was right but the hash uses old parameters: store a new one."""


@cache
def _dummy_hash() -> str:
    """A hash of a random secret with the current parameters, made once."""
    return hasher.hash(secrets.token_urlsafe(32))


def hash_password_sync(password: str) -> str:
    return hasher.hash(password)


def verify_password_sync(password_hash: str | None, password: str) -> Verification:
    if password_hash is None:
        _check(_dummy_hash(), password)
        return Verification(ok=False)
    if not _check(password_hash, password):
        return Verification(ok=False)
    return Verification(ok=True, needs_rehash=hasher.check_needs_rehash(password_hash))


def _check(password_hash: str, password: str) -> bool:
    try:
        return hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def hash_password(password: str) -> str:
    """The Argon2id hash of `password`, to store in `User.password_hash`."""
    return await to_thread.run_sync(hash_password_sync, password)


async def verify_password(password_hash: str | None, password: str) -> Verification:
    """Check `password` against a stored hash (None: no password set, always fails
    after the same work as a real check)."""
    return await to_thread.run_sync(verify_password_sync, password_hash, password)
