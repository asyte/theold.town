"""Signing in to the admin host: passwords, sessions and CSRF protection.

- `passwords.py`: Argon2id hashing. `password_policy.py`: what makes a password
  acceptable, with the common-password list in `data/`.
- `sessions.py`: server-side sessions and the `current_user` dependency.
- `csrf.py`: the CSRF token and checks; `csrf_field()` in templates.
- `cookies.py`: the session and CSRF cookies, set on the admin host only.
- `middleware.py`: `AuthMiddleware`, which runs the CSRF check and writes the cookies.
- `security_events.py`: recording security events (sign-ins, password and session
  changes) and deleting old ones. `throttle.py`: slowing down repeated failed sign-ins.
- `routes.py`: sign-in and sign-out. `jobs.py`: the daily purges of ended sessions
  and old security events.
"""
