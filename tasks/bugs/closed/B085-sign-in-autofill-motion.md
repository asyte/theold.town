B085: Email and password fields briefly pop out during sign-in autofill
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/182
Found: 2026-12-22, M1.015

Occurrences:
- 2026-12-22, M1.015. The owner reported that both fields briefly pop out when a password manager fills saved credentials on the admin sign-in page.

Error Lines:
- Visual issue. No error message reported.

Evidence:
- `app/templates/admin/sign_in.html:28-37` marks the email and password inputs with `autocomplete="username"` and `autocomplete="current-password"`.
- The shared input styles in `app/static/css/admin.css` specify no animation. In a clean Chrome 159 profile on Windows, both fields stayed in place during manual entry, keyboard focus changes and automatic filling of a saved test login with reduced motion on and off.
- [Bitwarden's autofill stylesheet](https://github.com/bitwarden/clients/blob/main/apps/browser/src/autofill/content/autofill.css) scales fields to 120% and back over 200 ms. Simulating that animation in Chromium reproduced the pop-out.

Known:
- The owner wants form fields to stay still during autofill, focus changes and manual entry. Avoid similar effects such as pulsing, scaling or shifting, regardless of the user's reduced-motion setting.

Outcome:
- The owner confirmed that Bitwarden caused the motion. Closed without changing the application or overriding the extension's animation preferences.
