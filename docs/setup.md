# Database setup: quick start

The short version of getting a working development database. Each step is explained in [dev-setup.md](dev-setup.md#4-postgresql-18-and-postgis), along with Python, Redis and the rest.

## Before you start

- PostgreSQL 18 with the PostGIS bundle (from Stack Builder) is installed on port 5432, and you know the `postgres` superuser's password.
- `.venv` is activated and `.env` exists (`Copy-Item .env.example .env`).

## Set up

```powershell
python scripts/dev-db-setup.py   # asks for the postgres password
alembic upgrade head             # creates the tables
```

`dev-db-setup.py` creates the `theoldtown` role and two databases: `theoldtown` for development and `theoldtown_test` for the tests. It turns on PostGIS and `pg_trgm` in both. It is safe to run again, and doesn't touch existing data. To skip the password prompt, run `$env:PGPASSWORD = "..."` first.

## Check that it worked

```powershell
alembic current                  # prints a revision ending in "(head)"
python -m pytest -m db           # the database tests pass, none skipped
```

Or start the app (`python scripts/dev-start.py`) and open <http://localhost/healthz>: it should show `"database": true`.

## If something goes wrong

| Problem | Fix |
| --- | --- |
| `password authentication failed for user "postgres"` | Wrong superuser password. Try again, or reset it with pgAdmin. |
| `password authentication failed for user "theoldtown"` | The role's password doesn't match `.env`. Run `python scripts/dev-db-setup.py` again, which resets it. |
| `could not connect` / connection refused | PostgreSQL isn't running: start the **postgresql-x64-18** service. Or another version is on port 5432 (see dev-setup.md). |
| `extension "postgis" is not available` | PostGIS isn't installed. Run Stack Builder and install the PostGIS bundle for PostgreSQL 18. |
| Database tests are skipped | PostgreSQL isn't reachable, or `theoldtown_test` is missing. Run the setup again. |

## Start over

```powershell
python scripts/dev-db-reset.py   # empties both databases (asks first)
alembic upgrade head
```
