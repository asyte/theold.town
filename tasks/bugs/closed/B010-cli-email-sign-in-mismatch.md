B010: Admin setup accepts email addresses the sign-in form refuses
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/48
Found: 2026-12-16, M1.019

Occurrences:
- 2026-12-16, M1.019. Use the admin creation email validator with `a@exam_ple.org` or `josé@example.org`. Enter the same address in the normal sign-in page in Chromium.

Error Lines:
- `looks_like_email` returned true for both addresses. The rendered email field returned false from `checkValidity()` and prevented submission.

Evidence before the fix:
- `app/cli.py:136-160` accepts the address using `app/models/user.py:41-48` and reports the account is ready.
- `app/templates/admin/sign_in.html:24-33` uses browser validation for the email field.

Known:
- Verified the discrepancy against the real sign-in form in Chromium. A conventional `user@example.org` passed both checks. A sole admin created with an incompatible address cannot use that form.

Outcome:
- Admin setup, profile edits and sign-in use the same validation. Addresses must fit the HTML email field, have a dotted domain and fit in 254 characters. Use ASCII, including Punycode for international domains.
- `theoldtown user change-email --email OLD_EMAIL --new-email NEW_EMAIL` repairs an existing account even when the old address fails validation. It checks the replacement for validity and uniqueness and records an EMAIL_CHANGED security event. See docs/commands.md and docs/ops/admin-recovery.md.
- Chromium tests sign in after CLI setup, a profile edit and recovery of a legacy address. Unit and integration tests cover the reported inputs, length limits, generic sign-in failures, duplicate addresses and security events.
