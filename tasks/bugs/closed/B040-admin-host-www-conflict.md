B040: The app accepts an admin subdomain that redirects away from sign-in
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/78
Found: 2026-12-16, M1.006

Occurrences:
- 2026-12-16, M1.006. Use `BASE_DOMAIN=localhost` and `ADMIN_SUBDOMAIN=www` in a test settings object. Classify the resulting `admin_host` and open the sign-in path on that host.

Error Lines:
- The settings load successfully but the configured admin host is classified as `www`. Requests redirect to the apex and the admin panel cannot be reached there.

Evidence before the fix:
- `app/config.py:139-140,173-207` normalizes the configured host components without checking this conflict.
- `app/hosts.py:158-166,204-205` handles the www alias before checking for the admin host.

Known:
- Reproduced by constructing settings and calling the host classifier locally. Both routing decisions claim the same address. Operators should receive an actionable configuration error before startup.

Outcome:
- Settings reject `ADMIN_SUBDOMAIN` if it normalizes to `www`. The error explains the redirect and asks the operator to choose another subdomain. `.env.example` documents the reservation.
- Tests cover case, trailing dots and surrounding whitespace. A routing test confirms that `Manage.` still serves the sign-in page at `manage.theold.town`.
