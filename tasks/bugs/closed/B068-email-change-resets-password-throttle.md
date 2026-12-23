B068: Changing the account email resets the limit on current-password guesses
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/170
Found: 2026-12-21, M1.018

Occurrences:
- 2026-12-21, M1.018. Signed in, five wrong current passwords on `/account/password`, then three rounds of changing the email on `/account/profile` and guessing five more times.

Error Lines:
- Before any email change the sixth guess was refused: `[400, 400, 400, 400, 400, 429]`. After each change: `[400, 400, 400, 400, 400]`. Every guess after a change was checked against the password; none was throttled.

Evidence before the fix:
- `app/admin/account.py:276-279` throttles the check by `email_key(user.email, settings)`, the account's current email, and `app/admin/account.py:288-295` records each failure under that key.
- `app/admin/account.py:195-209` and `app/admin/account.py:235-236` change the email without the current password, so the same session can move the account to an address with no failures.
- `app/auth/throttle.py:49-54` says a wrong current password counts against the account's email "so a stolen session cannot be used to guess the password". `app/auth/throttle.py:140-153` counts failures only by email key and by address.

Known before the fix:
- Reproduced in a PostgreSQL integration test through the real forms, rolled back afterwards.
- The per-address limit (20 free failures) still applies, but a session is not tied to an address (`app/auth/sessions.py` records the IP only at sign-in), so guesses can come from many.
- The changed email also stops the owner signing in with their own address until `theoldtown user change-email` puts it back.

Outcome:
- Current-password checks now count failures by `SecurityEvent.user_id` as well as email and IP address. The longest wait applies. A transaction lock on the account keeps concurrent checks in order across email changes.
- The account uses the same 24-hour window and delay as the email. A successful sign-in or password reset restarts its count. Public sign-in still uses email and IP only. The profile form is unchanged.
- The PostgreSQL regression test confirmed that changing the email used to let the password change go through during the wait. The form now returns 429 with `Retry-After` without checking the password. Tests also cover failures split across emails, both ways to restart the account count and the account lock.
