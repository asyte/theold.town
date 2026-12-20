B051: The account form silently shortens some valid Unicode passwords
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/129
Found: 2026-12-19, M1.018

Occurrences:
- 2026-12-19, M1.018. Enter the same 70 supplementary Unicode characters into both new password fields using an isolated Chromium input with the form’s length limit.

Error Lines:
- Chromium kept 64 of the 70 characters. The server accepted all 70 under the password policy.

Evidence before the fix:
- `app/auth/password_policy.py:10-11,30-31,65-70` uses a maximum of 128 Unicode code points.
- `app/templates/admin/account.html:47-51` applies the same number as HTML `maxlength`, measured in UTF-16 code units. `app/templates/admin/sign_in.html:35-37` has no equivalent cutoff.

Known:
- A synthetic, varied sequence passed `password_problems` in full. Both new password fields can retain the same shorter value, so confirmation can succeed while a later sign-in with the intended text fails. No actual password was changed.

Outcome:
- Both new password fields submit the full value. The server still enforces the limit of 128 Unicode code points and shows the existing length error when the password is too long.
- A Chromium test pastes a mixed Unicode password of 128 code points into both fields, changes the password, signs out and signs in again. Before the fix, the first field kept only 102 code points.
- An integration test checks that a password of 129 code points shows the length error and leaves the saved password unchanged.
