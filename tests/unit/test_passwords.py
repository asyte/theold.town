"""Password hashing (app/auth/passwords.py), the password policy
(app/auth/password_policy.py) and the `next` check after sign-in (app/auth/routes.py)."""

import pytest
from argon2 import PasswordHasher, Type

from app.auth import passwords
from app.auth.password_policy import (
    MAX_LENGTH,
    MIN_LENGTH,
    PasswordProblem,
    common_passwords,
    describe,
    password_problems,
)
from app.auth.routes import safe_next, sign_in_url

GOOD = "plum orchard by the mill race"

# --- Hashing ----------------------------------------------------------------------


def test_hash_is_argon2id_with_owasp_parameters() -> None:
    hashed = passwords.hash_password_sync(GOOD)
    assert hashed.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert passwords.hash_password_sync(GOOD) != hashed  # a new salt each time


def test_verify_accepts_the_right_password_only() -> None:
    hashed = passwords.hash_password_sync(GOOD)
    assert passwords.verify_password_sync(hashed, GOOD) == passwords.Verification(ok=True)
    assert not passwords.verify_password_sync(hashed, GOOD + "x").ok
    assert not passwords.verify_password_sync(hashed, "").ok


def test_verify_without_a_hash_fails_after_a_real_check(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real_check = passwords._check

    def spy(password_hash: str, password: str) -> bool:
        calls.append(password_hash)
        return real_check(password_hash, password)

    monkeypatch.setattr(passwords, "_check", spy)
    assert not passwords.verify_password_sync(None, GOOD).ok
    assert len(calls) == 1
    assert calls[0].startswith("$argon2id$v=19$m=19456,t=2,p=1$")


def test_a_damaged_hash_fails_without_raising() -> None:
    assert not passwords.verify_password_sync("not a hash", GOOD).ok


def test_old_parameters_need_a_rehash() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    result = passwords.verify_password_sync(weak.hash(GOOD), GOOD)
    assert result == passwords.Verification(ok=True, needs_rehash=True)


@pytest.mark.asyncio
async def test_async_functions_run_the_same_checks() -> None:
    hashed = await passwords.hash_password(GOOD)
    assert (await passwords.verify_password(hashed, GOOD)).ok
    assert not (await passwords.verify_password(None, GOOD)).ok


# --- Policy -----------------------------------------------------------------------


def test_a_long_uncommon_password_is_accepted() -> None:
    assert password_problems(GOOD, email="admin@example.org") == []
    assert password_problems("x" * 11 + "y") == []  # no composition rules
    assert password_problems("ñandú y café ☕ juntos") == []


@pytest.mark.parametrize(
    ("password", "problem"),
    [
        ("short", PasswordProblem.TOO_SHORT),
        ("a" * (MIN_LENGTH - 1), PasswordProblem.TOO_SHORT),
        ("a" * (MAX_LENGTH + 1), PasswordProblem.TOO_LONG),
        ("qwerty123456", PasswordProblem.COMMON),
        ("QWERTY123456", PasswordProblem.COMMON),  # ignoring case
        ("1q2w3e4r5t6y", PasswordProblem.COMMON),
        ("ZZZZZZZZZZZZZZ", PasswordProblem.REPETITIVE),
        ("xyxyxyxyxyxyxy", PasswordProblem.REPETITIVE),
        ("qrsqrsqrsqrsqrs", PasswordProblem.REPETITIVE),
    ],
)
def test_weak_passwords_are_refused(password: str, problem: PasswordProblem) -> None:
    assert problem in password_problems(password)


def test_lengths_are_counted_in_characters() -> None:
    assert password_problems("é" * 6 + "ü" * 6) == []  # 24 bytes, 12 characters
    assert password_problems("é" * MAX_LENGTH + "x") == [PasswordProblem.TOO_LONG]


def test_the_email_address_is_refused() -> None:
    email = "Town.Historian@example.org"
    assert PasswordProblem.EMAIL in password_problems(email.lower(), email=email)
    assert PasswordProblem.EMAIL in password_problems("town.historian", email=email)


def test_the_common_list_is_bundled_and_lowercase() -> None:
    common = common_passwords()
    assert len(common) > 50_000
    assert all(MIN_LENGTH <= len(p) <= MAX_LENGTH for p in common)
    assert "qwerty123456" in common


def test_problems_read_as_sentences() -> None:
    assert describe(PasswordProblem.TOO_SHORT, str) == "Use at least 12 characters."
    assert describe(PasswordProblem.TOO_LONG, str) == "Use at most 128 characters."


# --- Where to go after signing in -------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/", "/photos", "/photos/12?tab=map&x=%2F%2Fevil", "/a/b#c", "/sign-in-help"]
)
def test_paths_on_this_host_are_kept(path: str) -> None:
    assert safe_next(path) == path


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "https://evil.example/",
        "http:/evil.example",
        "//evil.example/",
        "///evil.example/",
        "/\\evil.example",
        "\\\\evil.example",
        "/\t/evil.example",
        "/ /evil.example",
        "/\n/evil.example",
        "javascript:alert(1)",
        "photos",
        "/sign-in",
        "/sign-in?next=/",
        "/" + "a" * 3000,
    ],
)
def test_anything_else_goes_to_the_dashboard(value: str | None) -> None:
    assert safe_next(value) == "/"


def test_sign_in_url_carries_next_encoded() -> None:
    assert sign_in_url("/photos?tab=map") == "/sign-in?next=%2Fphotos%3Ftab%3Dmap"
    assert sign_in_url("/") == "/sign-in"
    assert sign_in_url("//evil.example") == "/sign-in"
