B068: Changing the account email resets the limit on current-password guesses
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/170
Found: 2026-12-21, M1.018

Occurrences:
- 2026-12-21, M1.018. Signed in, five wrong current passwords on `/account/password`, then three rounds of changing the email on `/account/profile` and guessing five more times.

Error Lines:
- Before any email change the sixth guess was refused: `[400, 400, 400, 400, 400, 429]`. After each change: `[400, 400, 400, 400, 400]`. Every guess after a change was checked against the password; none was throttled.

Evidence:
- `app/admin/account.py:276-279` throttles the check by `email_key(user.email, settings)`, the account's current email, and `app/admin/account.py:288-295` records each failure under that key.
- `app/admin/account.py:195-209` and `app/admin/account.py:235-236` change the email without the current password, so the same session can move the account to an address with no failures.
- `app/auth/throttle.py:49-54` says a wrong current password counts against the account's email "so a stolen session cannot be used to guess the password". `app/auth/throttle.py:140-153` counts failures only by email key and by address.

Known:
- Reproduced in a PostgreSQL integration test through the real forms, rolled back afterwards.
- The per-address limit (20 free failures) still applies, but a session is not tied to an address (`app/auth/sessions.py` records the IP only at sign-in), so guesses can come from many.
- The changed email also stops the owner signing in with their own address until `theoldtown user change-email` puts it back.

Unknown:
- Whether changing the email should also need the current password, before the confirmation email of M5.003.

Next Steps:
- Count failed password checks for the account as well (`SecurityEvent.user_id`), so the limit follows the account across email changes, or require the current password to change the email. Test that guesses after an email change are still throttled.
