"""Signing in to the admin host and what each user may open: passwords, sessions,
CSRF protection and authorization.

- `passwords.py`: Argon2id hashing. `password_policy.py`: what makes a password
  acceptable, with the common-password list in `data/`.
- `sessions.py`: server-side sessions and the `current_user` dependency.
- `csrf.py`: the CSRF token and checks; `csrf_field()` in templates.
- `cookies.py`: the session and CSRF cookies, set on the admin host only.
- `middleware.py`: `AuthMiddleware`, which runs the CSRF check and writes the cookies.
- `security_events.py`: recording security events (sign-ins, password and session
  changes) and deleting old ones. `throttle.py`: slowing down repeated failed sign-ins.
- `authorization.py`: who may open what. `admin_guard` requires a signed-in user on
  every admin-host route not marked public (`public.py`); `require_user`,
  `require_admin`, `require_municipality_access` and `scope_to_user` narrow it.
- `routes.py`: sign-in and sign-out. `jobs.py`: the daily purges of ended sessions
  and old security events.
"""
