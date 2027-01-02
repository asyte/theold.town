"""The setup and recovery command line (app/cli.py) against PostgreSQL.

Each command runs through Typer's test runner. The CLI's database session is
replaced by one inside a transaction that is rolled back after the test, run on an
event loop the test keeps (`asyncio.Runner`), so the test can look at the database
between commands.
"""

import asyncio
import secrets
import shutil
from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from click.testing import Result
from dbsupport import add_municipality
from httpx import ASGITransport, AsyncClient
from sqlalchemy import NullPool, func, select
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    AsyncTransaction,
    create_async_engine,
)
from test_photo import _asset
from test_sign_in import sign_in
from typer.testing import CliRunner

from app import cli
from app.auth import passwords, throttle
from app.auth.security_events import email_key
from app.config import get_settings
from app.db import get_session, utc_now
from app.main import create_app
from app.models.photo import ImageKind, PermissionBasis, Photograph, UsePermission
from app.models.place import Place
from app.models.security_event import SecurityEvent, SecurityEventKind, SecurityEventSource
from app.models.session import UserSession
from app.models.user import User, UserRole
from app.places import gazetteer
from app.places.search import search_places
from app.rights import CreativeCommons, RightsStatus

EMAIL = "admin@example.org"
PASSWORD = "plum orchard by the mill race"
NEW_PASSWORD = "lantern ferry under a cold moon"

Run = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]


@pytest.fixture
def db(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Run]:
    """Runs `work(session)` on the test's loop and session; the CLI uses the same."""
    engine = create_async_engine(database_url, poolclass=NullPool)

    async def begin() -> tuple[AsyncConnection, AsyncTransaction]:
        conn = await engine.connect()
        return conn, await conn.begin()

    async def end() -> None:
        await session.close()
        await transaction.rollback()
        await conn.close()
        await engine.dispose()

    with asyncio.Runner() as runner:
        conn, transaction = runner.run(begin())
        session = AsyncSession(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

        def run(work: Callable[[AsyncSession], Awaitable[Any]]) -> Any:
            async def call() -> Any:
                return await work(session)

            return runner.run(call())

        monkeypatch.setattr(cli, "run_with_session", run)
        try:
            yield run
        finally:
            runner.run(end())


def invoke(*args: str, typed: list[str] | None = None) -> Result:
    """Run `theoldtown ARGS`, typing each of `typed` at the prompts."""
    text = "".join(f"{line}\n" for line in typed) if typed else None
    return CliRunner().invoke(cli.cli, list(args), input=text)


def test_version_licenses(db: Run) -> None:
    async def seed(session: AsyncSession) -> tuple[str, str]:
        town = await add_municipality(session, "pontiac")
        photo = Photograph(municipality_id=town.id)
        complete = Photograph(
            municipality_id=town.id,
            use_permission=UsePermission(basis=PermissionBasis.OPEN_LICENSE),
        )
        session.add_all([photo, complete])
        await session.flush()
        legacy = _asset(photo, ImageKind.COLORIZED, made_by_project=True)
        compatible = _asset(
            photo, ImageKind.RESTORED, made_by_project=True, license=CreativeCommons.BY_SA
        )
        external = _asset(
            photo,
            ImageKind.RESTORED,
            rights_status=RightsStatus.CREATIVE_COMMONS,
            license=CreativeCommons.CC0,
        )
        original = _asset(complete, ImageKind.ORIGINAL)
        restored = _asset(complete, ImageKind.RESTORED, made_by_project=True)
        session.add_all([legacy, compatible, external, original, restored])
        await session.flush()
        for record in (photo, complete):
            record.rights_status = RightsStatus.CREATIVE_COMMONS
            record.license = CreativeCommons.BY_SA_2_0
        await session.commit()
        return (
            f"Photo {photo.id}, version {legacy.id}",
            f"/photos/{complete.id}#version-{restored.id}",
        )

    async def check_links(session: AsyncSession) -> None:
        app = create_app(get_settings())
        app.dependency_overrides[get_session] = lambda: session
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://admin.theold.town"
        ) as client:
            assert (await sign_in(client, EMAIL, PASSWORD)).status_code == 303
            for link in links:
                detail = await client.get(link)
                assert detail.status_code == 200
                assert f'id="{link.split("#")[1]}"' in detail.text
                assert "Update license" in detail.text

    empty = invoke("version-licenses")
    assert empty.exit_code == 0 and "Incompatible project versions: 0" in empty.output
    add_user(db)
    missing, path = db(seed)
    report = invoke("version-licenses")
    assert report.exit_code == 0, report.output
    links = [word for word in report.output.split() if word.startswith("/photos/")]
    db(check_links)
    assert links == [path]
    assert f"{path}  restored CC0  original CC-BY-SA-2.0" in report.output
    assert (
        f"{missing}  colorized CC0  original CC-BY-SA-2.0  "
        "Missing original image. Restore the original asset record and rerun the report."
    ) in report.output
    assert "Incompatible project versions: 2" in report.output


def add_user(db: Run, email: str = EMAIL, **values: Any) -> User:
    async def add(session: AsyncSession) -> User:
        user = User(
            email=email,
            display_name=values.pop("display_name", "Admin"),
            role=values.pop("role", UserRole.ADMIN),
            password_hash=values.pop("password_hash", passwords.hash_password_sync(PASSWORD)),
            **values,
        )
        session.add(user)
        await session.commit()
        return user

    result: User = db(add)
    return result


def add_sessions(db: Run, user: User, count: int) -> None:
    async def add(session: AsyncSession) -> None:
        now = utc_now()
        for _ in range(count):
            session.add(
                UserSession(
                    user_id=user.id,
                    token_hash=secrets.token_bytes(32),
                    expires_at=now + timedelta(hours=1),
                )
            )
        await session.commit()

    db(add)


def users(db: Run) -> list[User]:
    async def load(session: AsyncSession) -> list[User]:
        return list((await session.scalars(select(User))).all())

    result: list[User] = db(load)
    return result


def events(db: Run) -> list[SecurityEvent]:
    async def load(session: AsyncSession) -> list[SecurityEvent]:
        return list((await session.scalars(select(SecurityEvent))).all())

    result: list[SecurityEvent] = db(load)
    return result


def session_count(db: Run) -> int:
    async def count(session: AsyncSession) -> int:
        return int(await session.scalar(select(func.count()).select_from(UserSession)) or 0)

    result: int = db(count)
    return result


def assert_cli_event(event: SecurityEvent, kind: SecurityEventKind, user: User) -> None:
    assert (event.kind, event.source, event.user_id, event.ip) == (
        kind,
        SecurityEventSource.CLI,
        user.id,
        None,
    )


# --- admin create -------------------------------------------------------------


def test_admin_create_makes_an_admin_with_the_typed_password(db: Run) -> None:
    result = invoke(
        "admin", "create", "--email", EMAIL, "--name", " Ada ", typed=[PASSWORD, PASSWORD]
    )
    assert result.exit_code == 0, result.output
    assert f"Created the admin account {EMAIL} (Ada)" in result.output
    assert PASSWORD not in result.output

    [user] = users(db)
    assert (user.email, user.display_name, user.role, user.is_active) == (
        EMAIL,
        "Ada",
        UserRole.ADMIN,
        True,
    )
    assert passwords.verify_password_sync(user.password_hash, PASSWORD).ok
    [event] = events(db)
    assert_cli_event(event, SecurityEventKind.ACCOUNT_CREATED, user)


def test_admin_create_asks_again_until_the_password_is_acceptable(db: Run) -> None:
    typed = ["short", "short", PASSWORD, "something else", PASSWORD, PASSWORD]
    result = invoke("admin", "create", "--email", EMAIL, "--name", "Ada", typed=typed)
    assert result.exit_code == 0, result.output
    assert "Use at least 12 characters." in result.output
    assert "do not match" in result.output
    [user] = users(db)
    assert passwords.verify_password_sync(user.password_hash, PASSWORD).ok


def test_admin_create_refuses_the_email_as_password(db: Run) -> None:
    typed = [EMAIL, EMAIL, PASSWORD, PASSWORD]
    result = invoke("admin", "create", "--email", EMAIL, "--name", "Ada", typed=typed)
    assert result.exit_code == 0, result.output
    assert "Do not use your email address as your password." in result.output


@pytest.mark.parametrize(
    ("email", "name", "message"),
    [
        ("ADMIN@example.org", "Ada", "already exists"),
        ("not an email", "Ada", "is not an email address"),
        ("a@exam_ple.org", "Ada", "is not an email address"),
        ("josé@example.org", "Ada", "is not an email address"),
        ("new@example.org", "  ", "Give a name"),
        ("new@example.org", "x" * 101, "Give a name"),
    ],
)
def test_admin_create_refuses_bad_input_before_asking_for_a_password(
    db: Run, email: str, name: str, message: str
) -> None:
    add_user(db)
    result = invoke("admin", "create", "--email", email, "--name", name)
    assert result.exit_code == 1
    assert message in result.output
    assert "password" not in result.output.lower()
    assert len(users(db)) == 1
    assert events(db) == []


# --- password reset -----------------------------------------------------------


def test_password_reset_sets_the_password_and_lets_a_throttled_admin_in(db: Run) -> None:
    user = add_user(db, is_active=False)
    add_sessions(db, user, 2)
    key = email_key(EMAIL, get_settings())

    async def fail_many_times(session: AsyncSession) -> None:
        session.add_all(
            SecurityEvent(
                occurred_at=utc_now() - timedelta(seconds=1),
                kind=SecurityEventKind.SIGN_IN_FAILED,
                source=SecurityEventSource.WEB,
                email_key=key,
            )
            for _ in range(12)
        )
        await session.commit()

    async def wait(session: AsyncSession) -> int:
        return await throttle.wait_seconds(session, email_key=key, ip=None)

    db(fail_many_times)
    assert db(wait) > 0

    result = invoke("password", "reset", "--email", "Admin@Example.org", typed=[NEW_PASSWORD] * 2)
    assert result.exit_code == 0, result.output
    assert f"Reset the password of {EMAIL}" in result.output
    assert "sessions end --email" in result.output
    assert "deactivated" in result.output

    [stored] = users(db)
    assert passwords.verify_password_sync(stored.password_hash, NEW_PASSWORD).ok
    assert not passwords.verify_password_sync(stored.password_hash, PASSWORD).ok
    assert session_count(db) == 2  # ending them is its own command
    reset = [event for event in events(db) if event.kind == SecurityEventKind.PASSWORD_RESET]
    assert len(reset) == 1
    assert_cli_event(reset[0], SecurityEventKind.PASSWORD_RESET, user)
    assert reset[0].email_key == key
    assert db(wait) == 0


def test_password_reset_of_an_unknown_email_changes_nothing(db: Run) -> None:
    add_user(db)
    result = invoke("password", "reset", "--email", "nobody@example.org")
    assert result.exit_code == 1
    assert "No account has the email nobody@example.org" in result.output
    assert events(db) == []


@pytest.mark.parametrize("change", ["rename", "reassign", "delete"])
def test_password_reset_stops_if_the_account_changes_during_the_prompt(
    db: Run, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    original = add_user(db)
    other = add_user(db, "other@example.org")
    expected_hashes = {user.id: user.password_hash for user in (original, other)}

    async def change_account(session: AsyncSession) -> None:
        if change == "delete":
            await session.delete(original)
            del expected_hashes[original.id]
        else:
            original.email = "renamed@example.org"
            if change == "reassign":
                await session.flush()  # Free the address before the other account takes it.
                other.email = EMAIL
        await session.commit()

    def prompt(email: str) -> str:
        assert email == EMAIL
        db(change_account)
        return NEW_PASSWORD

    monkeypatch.setattr(cli, "_ask_new_password", prompt)
    result = invoke("password", "reset", "--email", EMAIL)
    assert result.exit_code == 1, result.output
    assert "start again" in result.output
    assert {user.id: user.password_hash for user in users(db)} == expected_hashes
    assert events(db) == []


# --- sessions end -------------------------------------------------------------


def test_sessions_end_ends_every_session_of_the_account(db: Run) -> None:
    user = add_user(db)
    add_sessions(db, user, 3)
    other = add_user(db, "second@example.org")
    add_sessions(db, other, 1)
    result = invoke("sessions", "end", "--email", EMAIL)
    assert result.exit_code == 0, result.output
    assert f"Ended 3 sessions of {EMAIL}." in result.output
    assert session_count(db) == 1  # the other account's
    [event] = events(db)
    assert_cli_event(event, SecurityEventKind.SESSIONS_ENDED, user)


def test_sessions_end_without_sessions_records_nothing(db: Run) -> None:
    add_user(db)
    result = invoke("sessions", "end", "--email", EMAIL)
    assert result.exit_code == 0, result.output
    assert "had no sessions. Nothing changed." in result.output
    assert events(db) == []


# --- user list, deactivate, activate ----------------------------------------


def test_user_list_shows_every_account(db: Run) -> None:
    result = invoke("user", "list")
    assert result.exit_code == 0, result.output
    assert "No accounts yet" in result.output

    user = add_user(db, display_name="Ada")
    add_sessions(db, user, 2)
    add_user(db, "old@example.org", display_name="Old", is_active=False, password_hash=None)

    lines = invoke("user", "list").output.splitlines()
    assert lines[0].split() == [
        "EMAIL", "NAME", "ROLE", "STATUS", "PASSWORD", "LAST", "SIGN-IN", "SESSIONS"
    ]  # fmt: skip
    assert lines[1].split() == [EMAIL, "Ada", "admin", "active", "set", "never", "2"]
    old = ["old@example.org", "Old", "admin", "deactivated", "none", "never", "0"]
    assert lines[2].split() == old
    assert events(db) == []


@pytest.mark.parametrize("old", ["a@exam_ple.org", "josé@example.org", "İ@example.org"])
def test_change_email_recovers_an_existing_account(db: Run, old: str) -> None:
    user = add_user(db, old, is_active=False)
    original_hash = user.password_hash
    result = invoke("user", "change-email", "--email", old, "--new-email", " Ada@Example.org ")
    assert result.exit_code == 0, result.output
    [saved] = users(db)
    assert saved.id == user.id
    assert saved.email == "Ada@Example.org"
    assert saved.password_hash == original_hash
    assert not saved.is_active
    [event] = events(db)
    assert_cli_event(event, SecurityEventKind.EMAIL_CHANGED, user)


@pytest.mark.parametrize(
    ("new", "code", "message"),
    [
        ("a@exam_ple.org", 1, "is not an email address"),
        ("josé@example.org", 1, "is not an email address"),
        ("OTHER@example.org", 1, "already exists"),
        (EMAIL.upper(), 0, "Nothing changed"),
    ],
)
def test_change_email_leaves_accounts_alone(db: Run, new: str, code: int, message: str) -> None:
    add_user(db)
    add_user(db, "other@example.org")
    result = invoke("user", "change-email", "--email", EMAIL, "--new-email", new)
    assert result.exit_code == code, result.output
    assert message in result.output
    assert {u.email for u in users(db)} == {EMAIL, "other@example.org"}
    assert events(db) == []


def test_deactivate_and_activate(db: Run) -> None:
    user = add_user(db)
    add_sessions(db, user, 2)

    result = invoke("user", "deactivate", "--email", EMAIL)
    assert result.exit_code == 0, result.output
    assert f"Deactivated {EMAIL}: it cannot sign in, and 2 sessions ended." in result.output
    assert "No active admin is left" in result.output
    [stored] = users(db)
    assert not stored.is_active
    assert session_count(db) == 0

    again = invoke("user", "deactivate", "--email", EMAIL)
    assert (again.exit_code, again.output.strip()) == (
        0,
        f"{EMAIL} is already deactivated. Nothing changed.",
    )

    result = invoke("user", "activate", "--email", EMAIL)
    assert result.exit_code == 0, result.output
    assert f"Activated {EMAIL}: it can sign in again." in result.output
    assert "no password" not in result.output
    [stored] = users(db)
    assert stored.is_active

    again = invoke("user", "activate", "--email", EMAIL)
    assert again.output.strip() == f"{EMAIL} is already active. Nothing changed."

    deactivated, activated = sorted(events(db), key=lambda event: event.occurred_at)
    assert_cli_event(deactivated, SecurityEventKind.ACCOUNT_DEACTIVATED, user)
    assert_cli_event(activated, SecurityEventKind.ACCOUNT_ACTIVATED, user)


def test_deactivating_one_of_two_admins_gives_no_warning(db: Run) -> None:
    add_user(db)
    add_user(db, "second@example.org")
    result = invoke("user", "deactivate", "--email", EMAIL)
    assert result.exit_code == 0, result.output
    assert "No active admin is left" not in result.output


def test_activating_an_account_without_a_password_says_how_to_set_one(db: Run) -> None:
    add_user(db, is_active=False, password_hash=None)
    result = invoke("user", "activate", "--email", EMAIL)
    assert "It has no password yet" in result.output
    assert f"theoldtown password reset --email {EMAIL}" in result.output


@pytest.mark.parametrize(
    "command",
    [
        ["sessions", "end"],
        ["user", "deactivate"],
        ["user", "activate"],
        ["user", "change-email", "--new-email", EMAIL],
    ],
)
def test_commands_refuse_an_unknown_email(db: Run, command: list[str]) -> None:
    result = invoke(*command, "--email", "nobody@example.org")
    assert result.exit_code == 1
    assert "No account has the email" in result.output


# --- places import ------------------------------------------------------------------

GAZETTEER = Path(__file__).resolve().parent.parent / "data" / "gazetteer"


def count_places(db: Run) -> int:
    async def count(session: AsyncSession) -> int:
        return await session.scalar(select(func.count()).select_from(Place)) or 0

    result: int = db(count)
    return result


def test_places_import_loads_a_folder_and_can_run_again(db: Run) -> None:
    for _attempt in range(2):
        result = invoke("places", "import", "--from", str(GAZETTEER))
        assert result.exit_code == 0, result.output
        assert "Imported 8 places and 4 townships and towns from 2025_Gaz_place" in result.output
        assert count_places(db) == 12


def test_places_import_reports_missing_files(db: Run, tmp_path: Path) -> None:
    result = invoke("places", "import", "--from", str(tmp_path))
    assert result.exit_code == 1
    assert "Nothing imported: no complete Gazetteer year" in result.output
    assert "place, cousubs and counties files for the same year" in result.output
    assert count_places(db) == 0


@pytest.mark.parametrize(
    ("file", "source"),
    [
        (gazetteer.PLACES, "places"),
        (gazetteer.SUBDIVISIONS, "county subdivisions"),
        (gazetteer.COUNTIES, "counties"),
    ],
)
def test_header_only_refresh_preserves_places_and_labels(
    db: Run, tmp_path: Path, file: str, source: str
) -> None:
    async def labels(session: AsyncSession) -> dict[str, str]:
        rows = await session.execute(select(Place.geoid, Place.county))
        return dict(rows.all())

    assert invoke("places", "import", "--from", str(GAZETTEER)).exit_code == 0
    before = db(labels)
    folder = shutil.copytree(GAZETTEER, tmp_path / "refresh")
    path = gazetteer.find_files(folder)[file]
    path.write_text(gazetteer.read_lines(path)[0] + "\n", encoding="utf-8")

    result = invoke("places", "import", "--from", str(folder))
    assert result.exit_code == 1
    assert f"Nothing imported: the {source} file holds no" in result.output
    assert db(labels) == before


def test_refresh_with_a_lost_leading_zero_preserves_search_results(db: Run, tmp_path: Path) -> None:
    async def find_city(session: AsyncSession) -> list[str]:
        return [place.geoid for place in await search_places(session, "canon city")]

    assert invoke("places", "import", "--from", str(GAZETTEER)).exit_code == 0
    folder = shutil.copytree(GAZETTEER, tmp_path / "refresh")
    path = gazetteer.find_files(folder)[gazetteer.PLACES]
    content = path.read_text(encoding="utf-8")
    path.write_text(content.replace("|0811810|", "|811810|", 1), encoding="utf-8")

    result = invoke("places", "import", "--from", str(folder))
    assert result.exit_code == 1
    assert "Nothing imported: the places file, line 2" in result.output
    assert count_places(db) == 12
    assert db(find_city) == ["0811810"]
