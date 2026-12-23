B085: Email and password fields briefly pop out during sign-in autofill
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/182
Found: 2026-12-22, M1.015

Occurrences:
- 2026-12-22, M1.015. The owner reported that both fields briefly pop out when a password manager fills saved credentials on the admin sign-in page.

Error Lines:
- Visual issue. No error message reported.

Evidence:
- `app/templates/admin/sign_in.html:28-37` marks the email and password inputs with `autocomplete="username"` and `autocomplete="current-password"`.
- `app/static/css/admin.css:192-202` defines the shared input styles. These rules specify no animation or transition.

Known:
- The owner wants form fields to stay still during autofill, focus changes and manual entry. Avoid similar effects such as pulsing, scaling or shifting, regardless of the user's reduced-motion setting.

Unknown:
- Which browser and password manager were in use, and whether the page, browser or extension produces the effect. The report has not yet been reproduced independently.

Next Steps:
- Open `/sign-in` with saved test credentials and select them from the password manager. Compare built-in browser autofill, extension autofill and manual entry to isolate the source.
- Remove any motion the app controls and check other forms that use the shared styles. Keep keyboard focus visible and preserve password-manager filling and saving.
- Verify that the fields stay in place throughout filling and focus changes with reduced motion both on and off. Document any effect controlled solely by the browser or extension.
