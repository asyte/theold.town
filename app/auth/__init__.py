"""Signing in to the admin host: sessions and CSRF protection.

- `sessions.py`: server-side sessions and the `current_user` dependency.
- `csrf.py`: the CSRF token and checks; `csrf_field()` in templates.
- `cookies.py`: the session and CSRF cookies, set on the admin host only.
- `middleware.py`: `AuthMiddleware`, which runs the CSRF check and writes the cookies.
- `routes.py`: sign-out. `jobs.py`: the daily purge of ended sessions.
"""
