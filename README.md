# The Old Town

The Old Town puts a town's historical photographs on its map. Each municipality gets its own site on a subdomain (for example `pontiac.theold.town`) where visitors browse old photos by place and date, see where each one was taken, and compare it with the street today. Representatives upload, describe and place the photos in an admin panel. It is one modular Python application (FastAPI with server-rendered Jinja templates) that runs natively on Linux in production and on Windows in development, with no Docker.

- Design: [docs/design.md](docs/design.md)
- Milestones and tasks, planned code layout and owner decisions: [tasks/README.md](tasks/README.md)
- How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md)
- Every command for running and working on the app: [docs/commands.md](docs/commands.md)
- Database setup in a few steps: [docs/setup.md](docs/setup.md)

## Run locally

Development runs natively on Windows 11 with Python 3.12. PostgreSQL 18 with PostGIS is installed on Windows, Redis runs in WSL2 Ubuntu, and uvicorn serves plain HTTP. There is no Docker, no nginx and no certificate in development; in production nginx handles HTTPS in front of the app. **[docs/dev-setup.md](docs/dev-setup.md)** walks through installing each piece. In short, in PowerShell:

```powershell
# One-time setup (after installing Python 3.12, PostgreSQL 18 + PostGIS and Redis in WSL2)
git config core.autocrlf false
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt -e .
pre-commit install
Copy-Item .env.example .env          # safe development defaults; see the comments inside
python scripts/dev-db-setup.py       # role, databases and PostGIS; safe to run again
alembic upgrade head                 # create the tables (dev-start.py also does this)

# Start: runs `alembic upgrade head`, then the app (Ctrl+C stops everything)
python scripts/dev-start.py

# Empty the development and test databases
python scripts/dev-db-reset.py
```

Database migrations are Alembic's, in [migrations/](migrations/README.md): `alembic upgrade head` brings the database up to date, and `alembic revision --autogenerate -m "..."` drafts a migration after a model in `app/models/` changes.

Then open <http://admin.localhost>. If port 80 is taken, set `DEV_PORT=8000` in `.env` and use `http://admin.localhost:8000`.

Checks, with `.venv` activated:

```powershell
ruff check
ruff format --check
mypy
python -m pytest
```

The tests use the `theoldtown_test` database and set it up themselves (every migration, run once per test run); each test's writes are rolled back. Without PostgreSQL running, those tests are skipped; `python -m pytest -m "not db"` leaves them out on purpose.

## Dependencies

Direct dependencies are listed in `pyproject.toml`, and exact pins are kept in `requirements.txt` (runtime) and `requirements-dev.txt` (runtime plus dev tools). After changing `pyproject.toml`, regenerate the pins with Python 3.12 on Windows:

```powershell
pip-compile --strip-extras --no-emit-index-url -o requirements.txt pyproject.toml
pip-compile --extra dev --strip-extras --no-emit-index-url -o requirements-dev.txt pyproject.toml
pip-sync requirements-dev.txt && pip install -e .
```

Add `--upgrade` (or `--upgrade-package NAME`) to move pins forward.

Because the pins are compiled on Windows, they include a few Windows-only packages (such as `colorama`) that install harmlessly on Linux. They also leave out Linux-only extras such as `uvloop`, which uvicorn uses only to run faster.

## License

- **Code:** [GNU Affero General Public License v3.0 or later](LICENSE) (`AGPL-3.0-or-later`). Anyone may use, change and self-host The Old Town. If you run a modified copy as a website, you must offer its users the source code of your version.
- **Documentation** (`docs/`): [Creative Commons Attribution 4.0](docs/LICENSE) (CC BY 4.0).
- **Data download** (each municipality's photo locations and details as GeoJSON): CC BY 4.0.
- **Restorations and colorizations made by the project:** dedicated to the public domain (CC0 1.0) by default.
- **Photographs are not covered by any of these licenses.** Each photo keeps its own rights, which are shown with the photo.

Maps use OpenStreetMap data, © OpenStreetMap contributors, under the [Open Database License](https://opendatacommons.org/licenses/odbl/).

The reasons and the dependency check are in [docs/decisions/0001-license.md](docs/decisions/0001-license.md).
