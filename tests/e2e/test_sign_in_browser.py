"""Credentials set through the CLI and account settings must work in the sign-in form."""

from conftest import PASSWORD, in_thread, run_db
from playwright.sync_api import Page, expect
from sqlalchemy.ext.asyncio import AsyncSession
from typer.testing import CliRunner

from app.auth.passwords import hash_password_sync
from app.cli import cli
from app.models.user import User, UserRole


def sign_in(page: Page, live_server: str, email: str, password: str = PASSWORD) -> None:
    page.goto(live_server + "/sign-in")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(live_server + "/")


def test_sign_in_after_setup_and_profile_edit(page: Page, live_server: str) -> None:
    email = "Ada.L+maps@town-2.example.org"
    result = in_thread(
        CliRunner().invoke,
        cli,
        ["admin", "create", "--email", email, "--name", "Ada"],
        input=f"{PASSWORD}\n{PASSWORD}\n",
    )
    assert result.exit_code == 0, result.output
    sign_in(page, live_server, email)

    new_email = "ada_maps@xn--bcher-kva.example"
    page.goto(live_server + "/account")
    page.locator("#profile-email").fill(new_email)
    page.get_by_role("button", name="Save name and email").click()
    expect(page).to_have_url(live_server + "/account?done=profile")
    page.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(live_server + "/sign-in")
    sign_in(page, live_server, new_email)


def test_sign_in_after_unicode_password_change(
    page: Page, live_server: str, admin_user: str
) -> None:
    sign_in(page, live_server, admin_user)
    page.goto(live_server + "/account")
    page.get_by_label("Current password").fill(PASSWORD)

    # B051: 128 code points, but each train takes two UTF-16 units in the browser.
    password = "🚂é山x" * 32
    page.context.grant_permissions(["clipboard-write"], origin=live_server)
    page.evaluate("text => navigator.clipboard.writeText(text)", password)
    for label in ("New password", "New password again"):
        field = page.get_by_label(label, exact=True)
        field.press("Control+v")
        expect(field).to_have_value(password)
    page.get_by_role("button", name="Change password").click()
    expect(page).to_have_url(live_server + "/account?done=password")
    page.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(live_server + "/sign-in")
    sign_in(page, live_server, admin_user, password)


def test_sign_in_after_cli_recovery(page: Page, live_server: str, database_url: str) -> None:
    old = "josé@example.org"
    new = "jose@example.org"

    async def add(db: AsyncSession) -> None:
        db.add(
            User(
                email=old,
                display_name="José",
                role=UserRole.ADMIN,
                password_hash=hash_password_sync(PASSWORD),
            )
        )

    run_db(database_url, add)
    result = in_thread(
        CliRunner().invoke, cli, ["user", "change-email", "--email", old, "--new-email", new]
    )
    assert result.exit_code == 0, result.output
    sign_in(page, live_server, new)
