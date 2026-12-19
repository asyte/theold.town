# Admin setup and recovery

The admin account is created and recovered only from the command line, on the server, by someone with authorized access to it. There is no web page that does this and no way to do it without a working sign-in or server access ([design.md](../design.md), Security: Recovery). The commands are in `app/cli.py`.

## Running the commands

Run them on the server as the app's system user, from the app directory, with the app's own virtual environment, so they read the same `.env` (and so the same database) as the app:

```sh
sudo -u <app user> -H sh -c 'cd <app directory> && .venv/bin/theoldtown user list'
```

In the examples below, `theoldtown` stands for `.venv/bin/theoldtown`, run that way. In development on Windows, activate `.venv` in the repository root and run `theoldtown` (it is `.venv\Scripts\theoldtown.exe`).

| Command | What it does |
| --- | --- |
| `theoldtown admin create --email EMAIL --name NAME` | Creates an admin account. Asks for its password twice. |
| `theoldtown password reset --email EMAIL` | Sets a new password. Asks for it twice. Earlier failed sign-ins no longer delay that email. Sessions stay. |
| `theoldtown sessions end --email EMAIL` | Ends every session of the account: it is signed out on every device at its next click. |
| `theoldtown user list` | Lists every account: email, name, role, active or deactivated, whether a password is set, last sign-in and open sessions. |
| `theoldtown user change-email --email OLD_EMAIL --new-email NEW_EMAIL` | Replaces the sign-in address. The password, active status and sessions stay the same. |
| `theoldtown user deactivate --email EMAIL` | Stops the account from signing in and ends its sessions. |
| `theoldtown user activate --email EMAIL` | Lets a deactivated account sign in again. |

`theoldtown --help`, and `--help` after any command, describes the options.

Things to know:

- Email addresses are matched ignoring case. For setup and changes, use an ASCII address with a dotted domain, such as `admin+maps@example.org`, up to 254 characters. For an international domain, use its ASCII (Punycode) spelling. The part before `@` must also be ASCII.
- Passwords are typed at a hidden prompt, never on the command line, so they stay out of the shell history and the process list. A password must meet the same policy as on the account settings page: at least 12 characters, not a common password, not the account's email, not one character or short pattern repeated. A refused password is explained and asked for again. Ctrl+C stops without changing anything.
- If the account disappears or its email changes while you enter the password, `password reset` exits with status 1 without changing any password or recording a reset. Run `theoldtown user list` to confirm the intended account's current address before starting again. The old address may now belong to someone else.
- Each change is recorded as a security event with `source=cli` and no IP address. Once email sending exists (M3.004), the account's owner is also emailed about a reset password, ended sessions, or a deactivated or activated account.
- A command that finds nothing to change (no sessions to end, an account already active) says so and records nothing.
- Exit status: 0 when the command did its job or there was nothing to do; 1 when it was refused (unknown email, email already taken, invalid name); 2 when the options or the settings are wrong.

## Setting up: the first admin

After installing and migrating (`alembic upgrade head`), with nobody able to sign in yet:

1. Check that there are no accounts yet:

   ```sh
   theoldtown user list
   ```

   It prints `No accounts yet.`

2. Create the admin, then type the password twice when asked:

   ```sh
   theoldtown admin create --email admin@example.org --name "Ada Lovelace"
   ```

   It prints `Created the admin account admin@example.org (Ada Lovelace). It can sign in now.`

3. Sign in on the admin host (`https://admin.<BASE_DOMAIN>`) with that email and password, and save the password in a password manager.

## Scenario: the browser refuses the sign-in address

Older versions accepted some addresses the sign-in form cannot submit. A password reset leaves the address unchanged.

1. Run `theoldtown user list` and copy the account's current address.
2. Replace it with an unused address you control. Quote the old address so the shell passes it through unchanged.

   ```sh
   theoldtown user change-email --email 'a@exam_ple.org' --new-email admin@example.org
   ```

3. Sign in with the new address and the existing password, then update the saved login in your password manager.

## Scenario: forgotten password

The admin cannot sign in because the password is lost. Their sessions on other devices are not a risk, so they are left alone.

1. Find the account and check that it is active:

   ```sh
   theoldtown user list
   ```

2. Set a new password, typed twice:

   ```sh
   theoldtown password reset --email admin@example.org
   ```

   It prints `Reset the password of admin@example.org. Earlier failed sign-ins no longer delay it.` and a reminder that the account's sessions were not ended.

3. Sign in with the new password and save it in the password manager. If the sign-in page asked to wait after too many attempts, it no longer does for this email. (Failed attempts from the same IP address still count, but that limit is much higher.)

4. If `user list` showed the account as deactivated, `password reset` says so; run `theoldtown user activate --email admin@example.org` as well.

## Scenario: suspected compromised account

Someone else may know the password or have a signed-in session: an unknown device on the account settings page, a change nobody made, a lost laptop or phone. Take the account back first, then look into it.

1. Use `theoldtown user list` to confirm the account's current email. Set a new password you have never used before.

   ```sh
   theoldtown password reset --email admin@example.org
   ```

2. End every session, so whoever is signed in is signed out at their next click:

   ```sh
   theoldtown sessions end --email admin@example.org
   ```

   It prints `Ended N sessions of admin@example.org.` (or `had no sessions. Nothing changed.`).

3. Check the result: `theoldtown user list` shows the account active, with `0` sessions.

4. Sign in with the new password. On the account settings page, check the name and email, and that the only session listed is the one just started.

5. Check what changed while the account was in other hands (the activity log, from M1.020) and undo anything that was not yours.

6. If the server itself may have been reached, this is not enough: rotate `SECRET_KEY` and the other keys in `.env`, and follow the server's own incident steps.

To shut an account out completely while looking into it (for example a representative's, from phase 3), deactivate it instead: `theoldtown user deactivate --email ...` ends its sessions and refuses its sign-ins until `theoldtown user activate --email ...`. Deactivating the only admin is allowed, since the command line can bring it back; the command warns when no active admin is left.
