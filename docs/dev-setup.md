# Development setup on Windows 11

The Old Town is developed natively on Windows 11 and runs on Linux in production. There is no Docker, no nginx and no certificate in development:

- The app, the tests, the tools and the background jobs (the Celery worker and beat) run on Windows, in a Python 3.12 virtual environment (`.venv`).
- PostgreSQL with PostGIS is installed on Windows.
- WSL2 Ubuntu hosts only Linux-only software: Redis now, Valhalla later (M5.008). Windows forwards `localhost` to WSL2, so the app reaches Redis at `localhost:6379`.
- uvicorn serves plain HTTP. In production nginx handles HTTPS and passes requests on to the app, so the app itself never needs a certificate.
- Browsers on Windows send `*.localhost` to this computer, so `http://admin.localhost` and `http://pontiac.localhost` reach uvicorn directly, with no hosts-file changes.

Commands below are for PowerShell, run from the repository folder unless noted. Do the steps once, in order; [Daily use](#daily-use) covers starting and stopping.

## 1. Git line endings

The repository stores text files with LF line endings (`.gitattributes` enforces this). Let `.gitattributes` decide, rather than Git's Windows default:

```powershell
git config core.autocrlf false
```

If you cloned before setting this and `git status` shows files as changed when you have not edited them, run `git add --renormalize .` once.

## 2. Python 3.12

Install Python 3.12 from [python.org](https://www.python.org/downloads/windows/), or with the Python install manager (`py install 3.12`). Both include the `py` launcher. Check:

```powershell
py -3.12 --version
```

Create the virtual environment and install the pinned dependencies:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt -e .
python -m playwright install chromium
python scripts/install-pmtiles.py
pre-commit install
```

`playwright install chromium` downloads the browser the browser tests (`tests/e2e/`) drive; without it they are skipped. `install-pmtiles.py` puts the `pmtiles` program, which cuts map areas from the online basemap, into `.venv\Scripts` after checking its download against a pinned checksum; without it the tile tests are skipped.

If PowerShell refuses to run `Activate.ps1`, allow local scripts once with `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

All later commands assume `.venv` is activated: the prompt starts with `(.venv)`.

## 3. Settings file

```powershell
Copy-Item .env.example .env
```

The values in `.env.example` work for development as they are. The comments in that file explain each one.

## 4. PostgreSQL 18 and PostGIS

Development uses the same PostgreSQL major version as production: **PostgreSQL 18**.

1. Download the PostgreSQL 18 installer for Windows from [EDB](https://www.enterprisedb.com/downloads/postgres-postgresql-downloads) and run it. Keep port **5432**. Choose a password for the `postgres` superuser and keep it somewhere safe; the database scripts ask for it.
2. At the end, let the installer start **Stack Builder** (or run it later from the Start menu). Choose the PostgreSQL 18 installation, then **Spatial Extensions → PostGIS 3.x Bundle for PostgreSQL 18**, and install it. You do not need its sample database.
3. Keep the server private to this computer. In `C:\Program Files\PostgreSQL\18\data\postgresql.conf`, set:

   ```
   listen_addresses = 'localhost'
   ```

   Then restart the service: `Restart-Service postgresql-x64-18` in an administrator PowerShell, or restart **postgresql-x64-18** in the Services app.

If you have other PostgreSQL versions installed, make sure version 18 is the one on port 5432, or change the port in `DATABASE_URL` in `.env`.

Then create the app's role and databases ([setup.md](setup.md) has the short version, with checks and fixes for common problems):

```powershell
python scripts/dev-db-setup.py
```

The script reads `DATABASE_URL` from `.env`. It creates the `theoldtown` role and two databases, `theoldtown` (development) and `theoldtown_test` (tests). In each database it enables `postgis` and `pg_trgm`, which needs a superuser. It connects as `postgres` and asks for that password. To avoid the prompt, set `$env:PGPASSWORD` in the session first, or store the password in `%APPDATA%\postgresql\pgpass.conf`. `--admin-user` picks a different superuser.

Running it again is safe. It leaves existing data alone and only adds what is missing. It also sets the role's password back to the one in `.env`.

Then create the tables:

```powershell
alembic upgrade head
```

`python scripts/dev-start.py` also runs this every time it starts, so later migrations are applied without thinking about it. The tests prepare `theoldtown_test` themselves. Migrations are explained in [migrations/README.md](../migrations/README.md).

## 5. Redis in WSL2

Redis runs in WSL2 Ubuntu. If you do not have WSL2 with Ubuntu yet, run `wsl --install -d Ubuntu` in an administrator PowerShell and restart.

In an Ubuntu terminal:

```sh
sudo apt update
sudo apt install redis-server
sudo systemctl enable --now redis-server
```

Redis's default `/etc/redis/redis.conf` already listens only on this computer (`bind 127.0.0.1 -::1`); keep it that way. Check from Windows (PowerShell):

```powershell
Test-NetConnection localhost -Port 6379 -InformationLevel Quiet   # True
```

WSL2 stops its Linux system a short while after the last WSL window or program closes, and Redis stops with it. If the check above prints `False`, start it again from Windows with `wsl -u root service redis-server start`, or keep an Ubuntu terminal open while you work.

## 6. Start the app

```powershell
python scripts/dev-start.py
```

This starts the processes listed in `Procfile.dev`. First it runs the database migrations (`alembic upgrade head`) to completion; if they fail, nothing else starts. Then it starts uvicorn, serving HTTP on port 80 and reloading when files in `app/` change. It also starts the Celery worker, which runs background jobs (with `--pool=solo`, since Celery's default pool does not work on Windows), and Celery beat, which queues the periodic ones. Both need Redis. Open:

- <http://localhost>: the homepage
- <http://admin.localhost>: the admin panel
- <http://pontiac.localhost>: a municipality's site, once it is published. A draft answers 404; open it from its page in the admin panel with "Preview the site". An archived municipality's site answers 410, and a name no municipality has answers 404.
- <http://localhost/healthz>: the app's version and whether it reaches the database (any host)

Run `theoldtown basemap overview` once to build the map used during municipality setup and as a background on the dashboard and in Map settings before local tiles are ready. It takes about a minute. See [ops/basemap.md](ops/basemap.md).

A new municipality is found by name from the US Census list of places: run `theoldtown places import` once to load it (about 10 seconds; see [ops/places.md](ops/places.md)).

The `Host` header picks the site (`app/hosts.py`): anything that is not `localhost` or a single name in front of it, such as `127.0.0.1` or `a.b.localhost`, gets 404 for every page except `/healthz`.

Windows lets any program use port 80 without administrator rights. If another program already uses it (`Get-NetTCPConnection -LocalPort 80 -State Listen` shows it; IIS and some other Windows services take it), add `DEV_PORT=8000` to `.env`, and every URL then carries the port: `http://admin.localhost:8000`. Only the runner reads `DEV_PORT`, so `.env.example` (which lists the app's settings) does not include it.

Stop everything with **Ctrl+C** in that window. Press it a second time to stop at once instead of waiting for a clean shutdown.

`dev-start.py` is a small runner (`scripts/devrun.py`) rather than honcho or foreman. On Windows, honcho stops only the shell around each process and leaves uvicorn running and holding the port. The runner puts every process it starts in one Windows job, so all of them stop with it, even if the terminal window is closed.

## Daily use

Every command (start, migrations, checks, translations, dependencies) is listed in **[commands.md](commands.md)**.

Before `python scripts/dev-start.py`, make sure the services are running: PostgreSQL starts with Windows, and Redis starts in WSL (see [step 5](#5-redis-in-wsl2)).

Tests that need the database (marked `db`) use `theoldtown_test`. At the start of each test run they remove everything the app's role owns there and run every migration, and each test's writes are rolled back. If PostgreSQL is not running they are skipped (in CI, where `CI` is set, they fail instead); `python -m pytest -m "not db"` leaves them out. Tests that need Redis (marked `redis`) use its database 15, which they empty before and after each test; they are skipped the same way when Redis is not running, and `-m "not redis"` leaves them out.

## Tools added by later tasks

The **pmtiles** program is installed in [step 2](#2-python-312). Later tasks add more tools to this page. Each prefers a Windows build or a Python wheel, and uses WSL only for software with no Windows version:

- **pyosmium**, from its Windows wheels: OpenStreetMap imports (M2.005).
- **GDAL**, through the `rasterio` wheels or OSGeo4W: historical map tiles (M4.008).
- **Valhalla**, in WSL2: walking directions (M5.008).

## Keep code portable

Production is Linux, so code written on Windows must run there unchanged. Use `pathlib` for paths, call no shell-specific commands from Python, and choose libraries that install on both systems (see [CONTRIBUTING.md](../CONTRIBUTING.md#checks-and-tests)).
