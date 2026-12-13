# The Old Town

The Old Town puts a town's historical photographs on its map. Each municipality gets its own site on a subdomain (for example `pontiac.theold.town`) where visitors browse old photos by place and date, see where each one was taken, and compare it with the street today. Representatives upload, describe and place the photos in an admin panel. It is one modular Python application (FastAPI with server-rendered Jinja templates) that runs natively on Linux in production and on Windows in development, with no Docker.

- Design: [docs/design.md](docs/design.md)
- Milestones and tasks, planned code layout and owner decisions: [tasks/README.md](tasks/README.md)
- How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md)

## Run locally

Development runs natively on Windows 11 with Python 3.12. WSL2 Ubuntu is used only for Linux-only services such as Redis. The full setup, with PostgreSQL/PostGIS, Redis and HTTPS, is added in M1.004. For now, in PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt -e .
pre-commit install

# Checks
ruff check
ruff format --check
mypy app
python -m pytest

# Run the app
uvicorn app.main:create_app --factory --reload
```

## Dependencies

Direct dependencies are listed in `pyproject.toml`, and exact pins are kept in `requirements.txt` (runtime) and `requirements-dev.txt` (runtime plus dev tools). After changing `pyproject.toml`, regenerate the pins with Python 3.12 on Windows:

```powershell
pip-compile --strip-extras --no-emit-index-url -o requirements.txt pyproject.toml
pip-compile --extra dev --strip-extras --no-emit-index-url -o requirements-dev.txt pyproject.toml
pip-sync requirements-dev.txt && pip install -e .
```

Add `--upgrade` (or `--upgrade-package NAME`) to move pins forward.

Because the pins are compiled on Windows, they include a few Windows-only packages (such as `colorama`) that install harmlessly on Linux. They also leave out Linux-only extras such as `uvloop`, which uvicorn uses only to run faster.
