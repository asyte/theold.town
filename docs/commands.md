# Commands

Every command for running and working on The Old Town, in one place. Run them in PowerShell from the repository root with `.venv` activated (`.venv\Scripts\Activate.ps1`). First-time installation is in [dev-setup.md](dev-setup.md).

When a task adds a command, add it here.

## Run the app

| To | Run |
| --- | --- |
| Start everything (migrations, then the app) | `python scripts/dev-start.py` |
| Stop | Ctrl+C (twice to stop at once) |
| Start Redis if WSL stopped it | `wsl -u root service redis-server start` |

`dev-start.py` runs the web app, the Celery worker (background jobs) and Celery beat (periodic jobs). The worker does not reload: stop and start again after changing a job.

## Accounts

Setting up and recovering accounts from the command line; step-by-step scenarios in [ops/admin-recovery.md](ops/admin-recovery.md).

| To | Run |
| --- | --- |
| Create the admin (asks for the password twice) | `theoldtown admin create --email EMAIL --name NAME` |
| Reset a forgotten password (asks twice and stops if the account or its email changes) | `theoldtown password reset --email EMAIL` |
| Sign an account out on every device | `theoldtown sessions end --email EMAIL` |
| List every account | `theoldtown user list` |
| Correct a sign-in address, including one the browser refuses | `theoldtown user change-email --email OLD_EMAIL --new-email NEW_EMAIL` |
| Stop an account signing in, or let it again | `theoldtown user deactivate --email EMAIL`, `theoldtown user activate --email EMAIL` |

## Photo licenses

Run `theoldtown version-licenses` to list restored and colorized versions made
by the project whose licenses conflict with the original photo. This read-only
report prints the version type and both licenses for each conflict, then a count.

When the report gives an admin path, open it on the admin site and choose
**Update license** to save a compatible license without replacing the file.
If the original prohibits adaptations, check the original rights record before
deciding whether to remove the version.

**Missing original image** means the photo has no original image record in the
database. The admin page requires that record, so the report lists the photo
and version IDs instead of a path. Use those IDs to identify the affected photo,
restore its original asset record and rerun the report to get the admin path.
These versions still count toward the total.

## Background jobs

| To | Run |
| --- | --- |
| List the jobs the worker knows | `python -m app.jobs list` |
| Queue the sample job (the worker logs `ping: hello`) | `python -m app.jobs ping hello` |
| Queue a job by name (arguments as JSON) | `python -m app.jobs enqueue app.jobs.purge_old_failed_jobs` |
| Recover missed web image jobs and draft moves, and retry removal of web copies, private images, thumbnails and permission documents (also runs every five minutes) | `python -m app.jobs enqueue app.images.reconcile_web_images` |
| Retry a pending private file move for one draft (use its photograph UUID) | `python -m app.jobs enqueue app.images.move_photo PHOTO_ID` |
| Retry one failed web image or remove its retired web copies (use the image asset UUID) | `python -m app.jobs enqueue app.images.update_web_images ASSET_ID` |
| Run only a worker (as `Procfile.dev` does) | `celery -A app.jobs worker --pool=solo` |
| Run only beat | `celery -A app.jobs beat` |

Then open <http://localhost> (homepage), <http://admin.localhost> (admin panel) or <http://pontiac.localhost> (a municipality). With `DEV_PORT=8000` in `.env`, add `:8000` to each URL.

The public footer links to the GitHub tree for the commit identified by `git rev-parse --verify HEAD` at startup. Deploy a clean, published commit and restart the app after updating it. For a fork, a modified build or an installation without Git, set `SOURCE_CODE_URL` to a public copy of the exact source you run.

## Maps

With the app running, inspect the [published photo feed](api/geojson.md) in PowerShell.
Use `curl.exe` so the municipality subdomain resolves in Windows PowerShell 5.1.
Add the development port to the URL if configured.

```powershell
$feed = 'http://pontiac.localhost/photos.geojson'
$photos = curl.exe -fsS $feed | ConvertFrom-Json
$photos.features.Count
$photos.features.properties | Format-Table title, date_start, date_end, ar_ready
(curl.exe -fsS "${feed}?from=1912&to=1912" | ConvertFrom-Json).features.Count
```

To check caching, run these lines with the same `$feed`. The second request
prints `304` if the feed is unchanged. After publishing a test photo, repeat
only the last line with the old tag and expect `200`.

```powershell
$tag = (curl.exe -fsS -D - -o NUL $feed | Select-String '^etag: ').Line.Split(' ')[1]
"If-None-Match: $tag" | curl.exe -fsS -H '@-' -o NUL -w '%{http_code}' $feed
```

To inspect [address and photo search](api/search.md) on a published municipality,
use a local address or a phrase from a photo. The response lists nearby photos
first, followed by text matches.

```powershell
$search = curl.exe -fsS -G 'http://pontiac.localhost/search' --data-urlencode 'q=100 N Saginaw St' | ConvertFrom-Json
$search.point
$search.groups[0].photos | Format-Table title, distance_metres
$search.groups[1].photos | Format-Table title, photo_url
```

See [the basemap guide](ops/basemap.md) for setup and recovery. The commands and workers use the newest online build by default. Set `BASEMAP_LOCAL_FILE` to the absolute path of a saved `YYYYMMDD.pmtiles` build and restart workers to use it offline. An explicit `--source PATH_OR_URL` takes precedence for one command.

| To | Run |
| --- | --- |
| Install the `pmtiles` program into `.venv` (safe to run again) | `python scripts/install-pmtiles.py` |
| Build the overview for municipality setup and as a background until local tiles are ready. Publication needs the same PostgreSQL database as the worker. With `--source`, keep the `YYYYMMDD.pmtiles` filename to record the build date. Other names give an unknown date. | `theoldtown basemap overview` or `theoldtown basemap overview --source PATH_OR_URL` |
| Cut an area from the basemap into a file. `--region` accepts a GeoJSON Polygon or MultiPolygon, bare or in a Feature. The command checks the region before contacting the source and replaces an existing file only after verification. | `theoldtown basemap extract pontiac.pmtiles --bbox=-88.66,40.85,-88.59,40.91` (optional `--source PATH_OR_URL`, `--max-zoom`, or `--region area.geojson` instead of `--bbox`) |
| Save a full world build for offline recovery, using an available build date | `curl.exe -fO https://build.protomaps.com/YYYYMMDD.pmtiles` |
| Retry a failed tile job for one municipality using its UUID | `python -m app.jobs enqueue app.tiles.generate_municipality_tiles MUNICIPALITY_ID` |
| Queue generation for pending municipalities after deploying the tile worker | `python -m app.jobs enqueue app.tiles.maintain_municipality_tiles` (also runs hourly, checks for refreshes and removes expired files) |
| Update MapLibre, pmtiles.js, Terra Draw, fonts, sprites and the Protomaps style. The installed files stay in place until all downloads pass verification and Node.js builds the style. | `python scripts/vendor-map-assets.py`, after changing the pins in `scripts/mapvendor.py` |

### Regional OpenStreetMap extract

For local address search, set `OSM_EXTRACT_URL` to the public HTTPS URL of a
regional `.osm.pbf` file. The default covers [Michigan](https://download.geofabrik.de/north-america/us/michigan/),
including Pontiac. For another region, use its Geofabrik `-latest.osm.pbf` link.
Restart the worker after changing the URL.

| To | Run |
| --- | --- |
| Download and verify the first extract or retry a refresh now | `theoldtown osm refresh` |
| Queue the same refresh on a worker | `python -m app.jobs enqueue app.geocoding.refresh_osm_extract` |
| Build or retry one municipality's address and street tables using its UUID | `python -m app.jobs enqueue app.geocoding.refresh_municipality_addresses MUNICIPALITY_ID` |

Download the first verified file before creating municipalities. Creating one
with an outline or changing its tile areas queues a local import after the
save commits. For existing municipalities, run the import once per UUID after
the first download. Replacing the regional file alone leaves those tables
unchanged. An import failure leaves the previous rows in place.

Celery beat queues the refresh on the first of each month at 06:15 UTC. The
command and workers need access to the same `LOCAL_STORAGE_DIR`, even with S3.
The file lives outside the media folders at `osm/region.osm.pbf` under that
directory. Allow disk space for both the current file and the new download.

Each refresh checks the download against the provider's `.md5` file before
replacing the previous extract. If a transfer fails or the checksums differ,
the last verified file stays available. If the provider is updating the
extract, wait a few minutes and retry.

## Places

The US Census list of places a new municipality is picked from, and where outlines come from: [ops/places.md](ops/places.md).

| To | Run |
| --- | --- |
| Load or refresh the list of US places. If any file fails validation, including a malformed GEOID, the current list stays in place. | `theoldtown places import` (`--year 2025` for another year) |
| Load the newest year with all three national files in a folder | `theoldtown places import --from FOLDER` (`YYYY_Gaz_*_national.zip` or `.txt`, in any combination) |

## Database

First-time database setup, with checks: [setup.md](setup.md).

| To | Run |
| --- | --- |
| Create the role, databases and PostGIS (safe to run again) | `python scripts/dev-db-setup.py` |
| Apply new migrations | `alembic upgrade head` (`dev-start.py` also does this). [B047 reads private thumbnails during the upgrade](../migrations/README.md#private-thumbnail-checksums). |
| Draft a migration after changing a model | `alembic revision --autogenerate -m "what changed"` |
| Undo the last migration | `alembic downgrade -1`. Downgrading past `81f76c9edb28` stops if any photo or version uses a CC BY family license earlier than 4.0. CC0 remains valid. |
| Empty the development and test databases | `python scripts/dev-db-reset.py` (`--yes` skips the question) |

## Checks and tests

| To | Run |
| --- | --- |
| Lint | `ruff check` (`--fix` to fix what it can) |
| Formatting | `ruff format --check` (without `--check` to reformat) |
| Types | `mypy` |
| All tests | `python -m pytest` |
| Tests without the database or Redis (as CI runs them on Windows) | `python -m pytest -m "not db and not redis"` |
| Browser tests only (Playwright and axe-core in Chromium; they also need the database) | `python -m pytest tests/e2e` (`-m "not e2e"` skips them) |
| Install or update the browser the browser tests drive (after Playwright's pin changes) | `python -m playwright install chromium` |
| One file or test | `python -m pytest tests/unit/test_i18n.py -k selection` |
| Every pre-commit hook on every file | `pre-commit run --all-files` |
| Tests with coverage, as CI runs them (fails below the floor in `pyproject.toml`) | `python -m pytest --cov` (`--cov-report=html` for a browsable report in `htmlcov/`) |
| Known vulnerabilities in the runtime pins (CI's audit job) | `pip-audit -r requirements.txt --no-deps --disable-pip` |

## Translations

Workflow and how to mark strings: [CONTRIBUTING.md](../CONTRIBUTING.md#translations).

| To | Run |
| --- | --- |
| Extract marked strings into `app/i18n/messages.pot` | `python -m app.i18n extract` |
| Check the template is up to date (CI) | `python -m app.i18n extract --check` |
| Start a new language | `pybabel init -i app/i18n/messages.pot -d app/i18n -l fr_CA`, then add it to `app/i18n/languages.toml` |
| Bring every catalog up to date after extracting | `pybabel update -i app/i18n/messages.pot -d app/i18n` |
| Report how complete each catalog is | `python -m app.i18n check` |

## Dependencies

After changing `pyproject.toml` (details in [README.md](../README.md#dependencies)):

```powershell
pip-compile --strip-extras --no-emit-index-url -o requirements.txt pyproject.toml
pip-compile --extra dev --strip-extras --no-emit-index-url -o requirements-dev.txt pyproject.toml
pip-sync requirements-dev.txt; pip install -e .
```

Add `--upgrade-package NAME` to move one pin forward. Dependabot does this too, but only for the packages `pyproject.toml` names: every week it opens pull requests on GitHub with updated pins, and right away when one of them has a known vulnerability. A vulnerable transitive pin gets no pull request; CI's `pip-audit` job reports it, and `--upgrade-package NAME` fixes it.

Upgrade every pin, transitive ones included (Dependabot leaves those alone, so do this now and then and run the checks after):

```powershell
pip-compile --upgrade --strip-extras --no-emit-index-url -o requirements.txt pyproject.toml
pip-compile --upgrade --extra dev --strip-extras --no-emit-index-url -o requirements-dev.txt pyproject.toml
pip-sync requirements-dev.txt; pip install -e .
```

## Continuous integration

`.github/workflows/ci.yml` runs the checks above on every pull request and push to `master`: everything on Linux against PostgreSQL 18 with PostGIS, the checks that need no database on Windows, and `pip-audit` (not blocking yet). The coverage report is attached to each run as the `coverage` artifact. A pull request can be merged into `master` only when the `linux` and `windows` checks pass.
