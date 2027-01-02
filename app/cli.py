"""The setup and recovery command line, `theoldtown` (docs/ops/admin-recovery.md).

    theoldtown admin create --email EMAIL --name NAME   prompts for the password twice
    theoldtown password reset --email EMAIL             prompts for a new password twice
    theoldtown sessions end --email EMAIL               signs the account out everywhere
    theoldtown user list
    theoldtown user change-email --email EMAIL --new-email NEW_EMAIL
    theoldtown user deactivate --email EMAIL
    theoldtown user activate --email EMAIL
    theoldtown basemap overview                          a new world overview map
    theoldtown basemap extract OUT --bbox W,S,E,N        cut an area from the basemap
    theoldtown osm refresh                               refresh the regional OSM extract
    theoldtown places import                             load the Census list of US places
    theoldtown version-licenses                          report incompatible project licenses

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
import json
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password_policy import describe, password_problems
from app.auth.passwords import hash_password_sync
from app.auth.security_events import record_event
from app.auth.sessions import active_sessions, end_other_sessions
from app.config import ConfigError, get_settings
from app.db import dispose_engines, get_sessionmaker, utc_now
from app.geocoding import osm
from app.models.photo import ImageAsset, Photograph
from app.models.security_event import SecurityEventKind
from app.models.user import DISPLAY_NAME_MAX_LENGTH, User, UserRole, looks_like_email
from app.places import gazetteer
from app.places.boundary import is_outline
from app.storage import close_storages, get_storage
from app.tiles.basemap import BasemapError, BBox, configured_build, extract, refresh_overview


def _typer(help_text: str) -> typer.Typer:
    # Plain tracebacks: Rich's would print local variables, a typed password among them.
    return typer.Typer(
        help=help_text,
        no_args_is_help=True,
        add_completion=False,
        pretty_exceptions_enable=False,
    )


cli = _typer(
    "Set up and recover The Old Town's accounts, and look after its maps. Run on the "
    "server, in the app directory."
)
admin_cli = _typer("The admin account.")
password_cli = _typer("Passwords.")
sessions_cli = _typer("Signed-in sessions.")
user_cli = _typer("All accounts.")
basemap_cli = _typer("The basemap: OpenStreetMap tiles from the daily Protomaps build.")
osm_cli = _typer("Regional OpenStreetMap data for local address search.")
places_cli = _typer("The US Census list of places a new municipality is picked from.")
cli.add_typer(admin_cli, name="admin")
cli.add_typer(password_cli, name="password")
cli.add_typer(sessions_cli, name="sessions")
cli.add_typer(user_cli, name="user")
cli.add_typer(basemap_cli, name="basemap")
cli.add_typer(osm_cli, name="osm")
cli.add_typer(places_cli, name="places")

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


@cli.command("version-licenses")
def version_licenses() -> None:
    """List project versions whose licenses conflict with their originals."""

    async def report(db: AsyncSession) -> None:
        rows = await db.stream(
            select(
                Photograph.id,
                Photograph.license,
                ImageAsset.id,
                ImageAsset.kind,
                ImageAsset.license,
                Photograph.has_original(),
            )
            .join(ImageAsset)
            .where(~ImageAsset.license_allows_publication())
            .order_by(Photograph.id, ImageAsset.id)
        )
        count = 0
        async for photo_id, original, asset_id, kind, license, has_original in rows:
            details = f"{kind} {license}  original {original}"
            if has_original:
                typer.echo(f"/photos/{photo_id}#version-{asset_id}  {details}")
            else:
                typer.echo(
                    f"Photo {photo_id}, version {asset_id}  {details}  "
                    "Missing original image. Restore the original asset record "
                    "and rerun the report."
                )
            count += 1
        typer.echo(f"Incompatible project versions: {count}")

    run_with_session(report)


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


def _validate_email(email: str) -> None:
    if not looks_like_email(email):
        raise _fail(f"{email!r} is not an email address such as name@example.org.")


@admin_cli.command("create")
def create_admin(
    email: Email,
    name: Annotated[str, typer.Option("--name", help="The name shown in the admin panel.")],
) -> None:
    """Create an admin account. Prompts for its password twice."""
    email, name = email.strip(), name.strip()
    _validate_email(email)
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

    async def find(db: AsyncSession) -> tuple[uuid.UUID, str]:
        user = await _find_user(db, email)
        return user.id, user.email

    user_id, stored_email = run_with_session(find)
    password_hash = hash_password_sync(_ask_new_password(stored_email))

    async def reset(db: AsyncSession) -> bool:
        # The address may have changed hands while the operator typed the password.
        user = await db.get(User, user_id, with_for_update=True, populate_existing=True)
        if user is None or user.email != stored_email:
            raise _fail(
                "The account or its email changed. No password was reset. "
                "Check `theoldtown user list` and start again."
            )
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


@user_cli.command("change-email")
def change_email(
    email: Email,
    new_email: Annotated[str, typer.Option("--new-email", help="The new sign-in address.")],
) -> None:
    """Replace an account's email, even if the sign-in form refuses the old one."""
    email, new_email = email.strip(), new_email.strip()
    _validate_email(new_email)

    async def change(db: AsyncSession) -> bool:
        user = await _find_user(db, email)
        if looks_like_email(user.email) and user.email.lower() == new_email.lower():
            return False
        taken = await db.scalar(select(User.id).where(User.email_is(new_email), User.id != user.id))
        if taken is not None:
            raise _fail(f"An account with the email {new_email} already exists.")
        user.email = new_email
        await record_event(db, SecurityEventKind.EMAIL_CHANGED, user=user)
        await db.commit()
        return True

    if run_with_session(change):
        typer.echo(f"Changed the email of {email} to {new_email}.")
    else:
        typer.echo(f"{email} already uses that address. Nothing changed.")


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


# The basemap (app/tiles/basemap.py)


def _run_async[T](work: Awaitable[T]) -> T:
    async def main() -> T:
        try:
            return await work
        finally:
            await dispose_engines()
            await close_storages()

    return asyncio.run(main())


@basemap_cli.command("overview")
def make_overview(
    source: Annotated[
        str | None,
        typer.Option(
            help="A PMTiles file or URL to override BASEMAP_LOCAL_FILE or the newest build."
        ),
    ] = None,
) -> None:
    """Cut a new world overview map and make it current. Takes a minute or two."""
    settings = get_settings()
    try:
        overview = _run_async(refresh_overview(get_storage(settings), settings, source=source))
    except BasemapError as exc:
        raise _fail(f"No new overview map: {exc}") from exc
    typer.echo(
        f"The overview map is now {overview.path} (zoom 0-{overview.max_zoom}, "
        f"build date {overview.build_day or 'unknown'})."
    )


def _bbox(value: str) -> BBox:
    try:
        west, south, east, north = (float(part) for part in value.split(","))
        return BBox(west, south, east, north)
    except ValueError as exc:
        raise typer.BadParameter("give west,south,east,north in degrees") from exc


def _region(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise _fail(f"Cannot read --region {path} as GeoJSON: {exc}") from exc
    if isinstance(value, dict) and value.get("type") == "Feature":
        value = value.get("geometry")
    if not is_outline(value):
        raise _fail("Give --region a GeoJSON Polygon or MultiPolygon with closed, nonempty rings.")
    return value


@basemap_cli.command("extract")
def extract_area(
    output: Annotated[Path, typer.Argument(help="The PMTiles file to write.")],
    bbox: Annotated[
        str | None, typer.Option(help="The area: west,south,east,north in degrees.")
    ] = None,
    region: Annotated[
        Path | None, typer.Option(help="The area: a GeoJSON Polygon or MultiPolygon file.")
    ] = None,
    max_zoom: Annotated[int, typer.Option(min=0, max=15)] = 15,
    source: Annotated[
        str | None,
        typer.Option(
            help="A PMTiles file or URL to override BASEMAP_LOCAL_FILE or the newest build."
        ),
    ] = None,
) -> None:
    """Cut an area out of the basemap into a local file, without downloading the
    rest. For trying an area out; municipalities' tiles are made by a job."""
    if (bbox is None) == (region is None):
        raise _fail("Give the area with --bbox or --region (one of them).")
    area = _bbox(bbox) if bbox is not None else None
    shape = _region(region) if region is not None else None
    settings = get_settings()
    started = time.monotonic()
    try:
        if source is None:
            source = _run_async(configured_build(settings)).source
        extract(source, output, settings, max_zoom=max_zoom, bbox=area, region=shape)
    except BasemapError as exc:
        raise _fail(str(exc)) from exc
    size = output.stat().st_size / 1_000_000
    typer.echo(
        f"Wrote {output} ({size:.1f} MB) in {time.monotonic() - started:.0f}s from {source}."
    )


@osm_cli.command("refresh")
def refresh_osm() -> None:
    """Download the regional PBF from OSM_EXTRACT_URL and check its checksum."""
    try:
        path = asyncio.run(osm.refresh_extract(get_settings()))
    except osm.ExtractError as exc:
        raise _fail(f"No new OpenStreetMap extract: {exc}") from exc
    typer.echo(f"Verified and saved the OpenStreetMap extract at {path}.")


# The list of places (app/places/gazetteer.py)


async def _download_gazetteer(year: int | None, folder: Path) -> tuple[int, dict[str, Path]]:
    async with httpx.AsyncClient(
        headers={"User-Agent": gazetteer.USER_AGENT}, timeout=120, follow_redirects=True
    ) as client:
        if year is None:
            year = await gazetteer.newest_year(client, gazetteer.GAZETTEER_URL, utc_now().date())
        return year, await gazetteer.download(client, gazetteer.GAZETTEER_URL, year, folder)


@places_cli.command("import")
def import_places(
    year: Annotated[
        int | None,
        typer.Option(help="The Gazetteer's year (default: the newest published)."),
    ] = None,
    source: Annotated[
        Path | None,
        typer.Option(
            "--from",
            help="Use the newest year in this folder with all three national files "
            "(places, county subdivisions, counties), zipped or unpacked.",
            exists=True,
            file_okay=False,
        ),
    ] = None,
) -> None:
    """Download the Census Gazetteer and replace the list of places with it. Safe to
    run again; run it once a year for the new list."""
    try:
        with tempfile.TemporaryDirectory() as folder:
            if source is None:
                year, paths = asyncio.run(_download_gazetteer(year, Path(folder)))
                where = f"the {year} Census Gazetteer"
            else:
                paths = gazetteer.find_files(source)
                where = ", ".join(path.name for path in paths.values())
            rows = gazetteer.parse(paths)
    except gazetteer.GazetteerError as exc:
        raise _fail(f"Nothing imported: {exc}") from exc

    async def load(db: AsyncSession) -> gazetteer.ImportResult:
        result = await gazetteer.load(db, rows)
        await db.commit()
        return result

    result = run_with_session(load)
    typer.echo(
        f"Imported {result.places:,} places and {result.subdivisions:,} townships and towns "
        f"from {where}."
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
