"""The password policy, for every place a password is chosen: the recovery CLI
(M1.019), account settings (M1.018), invites and resets (M5.001, M5.003).

    problems = password_problems(password, email=user.email)
    if problems:
        ...show describe(problem, _) for each

The rules follow NIST SP 800-63B: length matters, composition rules do not.

- At least `MIN_LENGTH` (12) characters, at most `MAX_LENGTH` (128). Length is
  counted in Unicode characters, so a passphrase in any language works.
- Not one of the common passwords in `data/common-passwords.txt.gz` (see the README
  there), ignoring case.
- Not the account's email address or the part before the @.
- Not one character, or a short run of characters, repeated (`aaaaaaaaaaaa`,
  `abcabcabcabc`).

There are no rules about digits, capitals or symbols. Sign-in does not apply the
policy: a password set before a rule changed still signs in.
"""

import enum
import gzip
from collections.abc import Callable
from functools import cache
from pathlib import Path

from app.i18n import N_

MIN_LENGTH = 12
MAX_LENGTH = 128

COMMON_PASSWORDS_FILE = Path(__file__).resolve().parent / "data" / "common-passwords.txt.gz"


class PasswordProblem(enum.Enum):
    TOO_SHORT = N_("Use at least %(min)d characters.")
    TOO_LONG = N_("Use at most %(max)d characters.")
    COMMON = N_("This password is too common. Choose one that is harder to guess.")
    EMAIL = N_("Do not use your email address as your password.")
    REPETITIVE = N_("Do not repeat the same character or short pattern.")


def describe(problem: PasswordProblem, gettext: Callable[[str], str]) -> str:
    """The problem as a sentence in the request's language (`gettext(request)`)."""
    return gettext(problem.value) % {"min": MIN_LENGTH, "max": MAX_LENGTH}


@cache
def common_passwords() -> frozenset[str]:
    """The bundled list, read once."""
    with gzip.open(COMMON_PASSWORDS_FILE, "rt", encoding="utf-8") as file:
        return frozenset(line.strip().casefold() for line in file if line.strip())


def _is_repetitive(password: str) -> bool:
    """One to three characters repeated to fill the whole password."""
    for size in (1, 2, 3):
        unit = password[:size]
        if len(password) % size == 0 and unit * (len(password) // size) == password:
            return True
    return False


def password_problems(password: str, *, email: str | None = None) -> list[PasswordProblem]:
    """Every rule `password` breaks; empty if it is acceptable."""
    if len(password) < MIN_LENGTH:
        return [PasswordProblem.TOO_SHORT]
    if len(password) > MAX_LENGTH:
        return [PasswordProblem.TOO_LONG]
    problems = []
    folded = password.casefold()
    if folded in common_passwords():
        problems.append(PasswordProblem.COMMON)
    if email:
        address = email.casefold()
        if folded in (address, address.partition("@")[0]):
            problems.append(PasswordProblem.EMAIL)
    if _is_repetitive(folded):
        problems.append(PasswordProblem.REPETITIVE)
    return problems
