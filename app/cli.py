"""The setup and recovery command line, `theoldtown` (docs/ops/admin-recovery.md).

    theoldtown admin create --email EMAIL --name NAME   prompts for the password twice
    theoldtown password reset --email EMAIL             prompts for a new password twice
    theoldtown sessions end --email EMAIL               signs the account out everywhere
    theoldtown user list
    theoldtown user deactivate --email EMAIL
    theoldtown user activate --email EMAIL

The admin is created and recovered only here, by someone with access to the server:
there is no web-based bypass (docs/design.md, Security: Recovery). Run it on the
server as the app's system user, from the app directory, with the app's `.venv`
(`.venv/bin/theoldtown ...`), so it reads the same `.env` as the app.

Each command that changes an account records a security event with `source=cli`
(`app/auth/security_events.py`) and says what it changed. A command that finds
nothing to change says so and records nothing.

A password reset also starts the account's count of failed sign-ins again
(`app/auth/throttle.py`, `RESTART_KINDS`), so a locked-out admin can sign in at
once. It does not end the account's sessions: run `sessions end` as well when the
account may be in someone else's hands.

Passwords are typed at a hidden prompt, never given as options, so they do not end
up in the shell's history or the process list.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated

import typer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password_policy import describe, password_problems
from app.auth.passwords import hash_password_sync
from app.auth.security_events import record_event
from app.auth.sessions import active_sessions, end_other_sessions
from app.config import ConfigError, get_settings
from app.db import dispose_engines, get_sessionmaker
from app.models.security_event import SecurityEventKind
from app.models.user import DISPLAY_NAME_MAX_LENGTH, User, UserRole, looks_like_email


def _typer(help_text: str) -> typer.Typer:
    # Plain tracebacks: Rich's would print local variables, a typed password among them.
    return typer.Typer(
        help=help_text,
        no_args_is_help=True,
        add_completion=False,
        pretty_exceptions_enable=False,
    )


cli = _typer("Set up and recover The Old Town's accounts. Run on the server, in the app directory.")
admin_cli = _typer("The admin account.")
password_cli = _typer("Passwords.")
sessions_cli = _typer("Signed-in sessions.")
user_cli = _typer("All accounts.")
cli.add_typer(admin_cli, name="admin")
cli.add_typer(password_cli, name="password")
cli.add_typer(sessions_cli, name="sessions")
cli.add_typer(user_cli, name="user")

Email = Annotated[str, typer.Option("--email", help="The account's email address.")]


def run_with_session[T](work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Run `work` with a database session from the app's settings, in an event loop
    of its own. Tests replace this to use their rolled-back session."""

    async def main() -> T:
        try:
            async with get_sessionmaker(get_settings())() as db:
                return await work(db)
        finally:
            await dispose_engines()

    return asyncio.run(main())


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code=1)


async def _find_user(db: AsyncSession, email: str) -> User:
    user = await db.scalar(select(User).where(User.email_is(email)))
    if user is None:
        raise _fail(f"No account has the email {email}. `theoldtown user list` shows them all.")
    return user


def _ask_new_password(email: str) -> str:
    """Prompt until a password that meets the policy is typed the same way twice."""
    while True:
        password: str = typer.prompt(
            "New password", hide_input=True, confirmation_prompt="Type it again"
        )
        problems = password_problems(password, email=email)
        if not problems:
            return password
        for problem in problems:
            typer.echo(describe(problem, str), err=True)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


@admin_cli.command("create")
def create_admin(
    email: Email,
    name: Annotated[str, typer.Option("--name", help="The name shown in the admin panel.")],
) -> None:
    """Create an admin account. Prompts for its password twice."""
    email, name = email.strip(), name.strip()
    if not looks_like_email(email):
        raise _fail(f"{email!r} is not an email address such as name@example.org.")
    if not name or len(name) > DISPLAY_NAME_MAX_LENGTH:
        raise _fail(f"Give a name of 1 to {DISPLAY_NAME_MAX_LENGTH} characters.")

    async def check_free(db: AsyncSession) -> None:
        if await db.scalar(select(User.id).where(User.email_is(email))) is not None:
            raise _fail(f"An account with the email {email} already exists.")

    run_with_session(check_free)
    password_hash = hash_password_sync(_ask_new_password(email))

    async def create(db: AsyncSession) -> None:
        await check_free(db)  # again: someone may have taken it while the password was typed
        user = User(
            email=email, display_name=name, role=UserRole.ADMIN, password_hash=password_hash
        )
        db.add(user)
        await db.flush()
        await record_event(db, SecurityEventKind.ACCOUNT_CREATED, user=user)
        await db.commit()

    run_with_session(create)
    typer.echo(f"Created the admin account {email} ({name}). It can sign in now.")


@password_cli.command("reset")
def reset_password(email: Email) -> None:
    """Set a new password for an account. Prompts for it twice."""
    email = email.strip()

    async def find(db: AsyncSession) -> str:
        return (await _find_user(db, email)).email

    stored_email = run_with_session(find)
    password_hash = hash_password_sync(_ask_new_password(stored_email))

    async def reset(db: AsyncSession) -> bool:
        user = await _find_user(db, email)
        user.password_hash = password_hash
        # With the account's email key, so failed sign-ins stop delaying it (throttle).
        await record_event(
            db,
            SecurityEventKind.PASSWORD_RESET,
            user=user,
            email=user.email,
            settings=get_settings(),
        )
        await db.commit()
        return user.is_active

    active = run_with_session(reset)
    typer.echo(f"Reset the password of {stored_email}. Earlier failed sign-ins no longer delay it.")
    typer.echo(
        "Its sessions were not ended: run `theoldtown sessions end --email "
        f"{stored_email}` to sign it out everywhere."
    )
    if not active:
        typer.echo(
            "The account is deactivated and cannot sign in until "
            f"`theoldtown user activate --email {stored_email}`."
        )


@sessions_cli.command("end")
def end_sessions(email: Email) -> None:
    """End every session of an account, signing it out on every device."""
    email = email.strip()

    async def end(db: AsyncSession) -> tuple[str, int]:
        user = await _find_user(db, email)
        ended = await end_other_sessions(db, user, keep=None)
        if ended:
            await record_event(db, SecurityEventKind.SESSIONS_ENDED, user=user)
        await db.commit()
        return user.email, ended

    stored_email, ended = run_with_session(end)
    if ended:
        typer.echo(f"Ended {_plural(ended, 'session')} of {stored_email}.")
    else:
        typer.echo(f"{stored_email} had no sessions. Nothing changed.")


@user_cli.command("list")
def list_users() -> None:
    """List every account: email, name, role, status and when it last signed in."""

    async def load(db: AsyncSession) -> list[list[str]]:
        settings = get_settings()
        rows = []
        for user in await db.scalars(select(User).order_by(User.role, User.email)):
            sessions = len(await active_sessions(db, user, settings))
            last = user.last_sign_in_at
            rows.append(
                [
                    user.email,
                    user.display_name,
                    user.role.value,
                    "active" if user.is_active else "deactivated",
                    "set" if user.password_hash else "none",
                    last.strftime("%Y-%m-%d %H:%M UTC") if last else "never",
                    str(sessions),
                ]
            )
        return rows

    rows = run_with_session(load)
    if not rows:
        typer.echo("No accounts yet. Create the admin with `theoldtown admin create`.")
        return
    header = ["EMAIL", "NAME", "ROLE", "STATUS", "PASSWORD", "LAST SIGN-IN", "SESSIONS"]
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    for row in [header, *rows]:
        typer.echo("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)))


@user_cli.command("deactivate")
def deactivate_user(email: Email) -> None:
    """Stop an account from signing in, and end its sessions."""
    email = email.strip()

    async def deactivate(db: AsyncSession) -> tuple[str, int, bool] | None:
        user = await _find_user(db, email)
        if not user.is_active:
            return None
        user.is_active = False
        ended = await end_other_sessions(db, user, keep=None)
        await record_event(db, SecurityEventKind.ACCOUNT_DEACTIVATED, user=user)
        others = await db.scalar(
            select(User.id).where(User.role == UserRole.ADMIN, User.is_active, User.id != user.id)
        )
        await db.commit()
        return user.email, ended, user.role == UserRole.ADMIN and others is None

    result = run_with_session(deactivate)
    if result is None:
        typer.echo(f"{email} is already deactivated. Nothing changed.")
        return
    stored_email, ended, no_admin_left = result
    typer.echo(
        f"Deactivated {stored_email}: it cannot sign in, and {_plural(ended, 'session')} ended."
    )
    if no_admin_left:
        typer.echo(
            "No active admin is left. `theoldtown user activate --email "
            f"{stored_email}` brings this one back."
        )


@user_cli.command("activate")
def activate_user(email: Email) -> None:
    """Let a deactivated account sign in again."""
    email = email.strip()

    async def activate(db: AsyncSession) -> tuple[str, bool] | None:
        user = await _find_user(db, email)
        if user.is_active:
            return None
        user.is_active = True
        await record_event(db, SecurityEventKind.ACCOUNT_ACTIVATED, user=user)
        await db.commit()
        return user.email, user.password_hash is not None

    result = run_with_session(activate)
    if result is None:
        typer.echo(f"{email} is already active. Nothing changed.")
        return
    stored_email, has_password = result
    typer.echo(f"Activated {stored_email}: it can sign in again.")
    if not has_password:
        typer.echo(
            "It has no password yet: set one with "
            f"`theoldtown password reset --email {stored_email}`."
        )


def main() -> None:
    """The `theoldtown` entry point."""
    try:
        cli()
    except ConfigError as exc:
        typer.echo(f"The settings are not valid: {exc}", err=True)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
