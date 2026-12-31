# Project decisions

These dated owner decisions accompany the [design](../design.md) and the [license decision](0001-license.md). The ticket codes refer to the original scope. See [BARD Tracker](https://bardtracker.com/o/21/theold-town) for current work and dependencies.

- **No Docker** (2026-12-11): native installs everywhere; docs/design.md updated (Stack table, roadmap phase 3).
- **Python environment** (2026-12-11): Python 3.12 in a `.venv` created with `python3.12 -m venv .venv` (`py -3.12 -m venv .venv` on Windows), installed with pip. No uv.
- **Development environment** (2026-12-13, replaces the 2026-12-11 WSL setup): the app, tests, tools, Celery worker and PostgreSQL/PostGIS run natively on Windows 11. WSL2 Ubuntu only hosts Linux-only software: Redis, later Valhalla. Code must work on Windows and Linux; prefer libraries with Windows wheels (pyvips-binary, pyosmium, rasterio) over Linux-only command-line tools (M1.004, M1.011, M1.025, M1.030, M2.005, M4.008, M5.008).
- **Server over client** (2026-12-11): do as much as possible on the server. Exception: visitor location never leaves the phone, and The Old Town never knows where visitors are. Nearby photos are worked out on the phone (also offline); location features are hidden once location is denied or fails (M4.011). Tour routes are generated on the server and downloaded with offline tours; the phone's location (kept in the browser, works offline) shows a "you are here" dot and the next stop (M5.009–M5.011). Uploads are resized only on the server, after a warning, and can be replaced (M1.030, M1.036).
- **JavaScript** (2026-12-11): allowed basically everywhere it helps, not just for the map, sliders and AR. Pages still need accessible alternatives where WCAG requires them (for example the photo list beside the map). docs/design.md (Stack: App) updated.
- **Address search** (2026-12-11): an address query puts a hidden pin at the address and returns the photos around it, sorted by distance from the pin. Geocoding is local, built from OpenStreetMap data (M2.005, M2.006).
- **Licenses** (2026-12-11): code AGPL-3.0-or-later; docs CC BY 4.0; data download CC BY 4.0. Photos keep their own rights. The project's restorations and colorizations default to CC0 only when the original photo's rights allow it. For CC BY, BY-NC, BY-SA and BY-NC-SA originals, the default is the original license and version (M2.013). The data download never includes OpenStreetMap-derived data (2026-12-13). Recorded in docs/decisions/0001-license.md (M1.002).
- **Photo rights and permission** (2026-12-11): each photo keeps its own rights status, shown publicly. Separately and privately, the project records why it may show the photo (basis, who granted it, scope, documents). Uploaders confirm they have the right to share. Restored and colorized versions are allowed only when the original's rights permit altered versions (M1.029, M1.030, M1.032, M1.034, M1.036, M3.001).
- **Sign-in** (2026-12-11): email and password only (single factor), built to work with password managers. No passkeys or authenticator-app codes. docs/design.md updated (Security, Stack, Data model, roadmap, MVP criteria).
- **Places** (2026-12-11): a place is a point on the map plus a radius. "This place over time" lists the photos within the radius, in date order (M4.003). docs/design.md updated (Timeline).
- **Copyright claims** (2026-12-11): kept as simple and hands-off as possible. A complete, email-confirmed claim removes the photo automatically and that is the end of it; the claimant can withdraw it to bring the photo back. No counter-notices, lawsuit tracking or review, and no per-claim work for the admin (M3.007). A DMCA designated agent is registered once ($6, renewed every 3 years). docs/design.md updated (Flag this photo).
- **Community contributions** (2026-12-11): happen outside The Old Town. Each municipality gets a public profile page with a contact form (email and text, no attachments) that emails its representatives; representatives check the rights of any photo they receive before uploading it (M5.022). docs/design.md updated (Public features, roadmap phase 3).
- **AI cataloguing** (2026-12-11): no AI features. Representatives may use any tool they like (for example an AI app on their phone or in their browser) to help write descriptions, and enter the text as their own; The Old Town never handles AI services or API keys. docs/design.md updated (roadmap phase 3).
- **AI features** (2026-12-11): AI restoration is the only feature that edits images with AI. The optional upload check (M4.013) and machine translation (M5.015) also use AI services and stay.
- **AI restoration** (2026-12-11): one-click restore (fix fading and color) and colorize. The AI works on a small copy and only its color is laid over the stored photo, so detail is never altered. The engine (built-in script, self-hosted model or hosted service such as OpenAI's) is chosen by comparison in M4.020; hidden if the engine is missing or not working. A fixed number of free restorations per municipality per month; buying more waits for plans and billing (M4.020, M5.016). docs/design.md updated.
- **Image size** (2026-12-11): The Old Town is a website, not an archive. Uploads larger than 2,400 px on the long edge (configurable) are scaled down on upload and only that copy is kept; municipalities keep their own full-resolution scans. Images are stored and served as WebP; only the link-preview image is JPEG. Zoom uses the largest web copy, loaded only when the viewer is opened (M1.030, M1.031, M4.005). docs/design.md updated (Principles, Versions, Images).
- **Map extracts** (2026-12-11): each town's map is cut straight from Protomaps' published world map online, reading only the parts needed; no large map files are stored. Only a small low-zoom world map is kept, for the homepage and admin overview (M1.025, M1.027).
- **Finding municipalities** (2026-12-11): the admin types a town name with autocomplete from a local copy of the US Census list of places; its official outline (Census, or OpenStreetMap as fallback and outside the US) becomes the first tile area and default view (M1.037). docs/design.md updated.
- **Image library** (2026-12-11): pyvips, wrapped in one `app/images/` module (M1.030, M1.031).
- **No IP location** (2026-12-12): the homepage opens on all municipalities. Visitors can type a city (autocomplete from the local Census places list) to list the closest sites, or use a "Find the nearest town" button that works on the phone, like nearby photos (M5.013).
- **Storage layout** (2026-12-12): a private and a public bucket, with a folder per municipality in each, instead of a bucket per municipality (M1.012).
- **Lighter checks** (2026-12-11): no per-file license headers and no page-speed budget (M1.002, M3.003). Screen reader support stays a requirement for the pilot launch.
- **Strict typing** (2026-12-11): mypy strict on `app/` from the first commit; untyped libraries get narrow overrides and typed wrappers (M1.001).
- **HTTPS proxy** (2026-12-11, changed 2026-12-13): nginx in production terminates HTTPS (certbot DNS-01 for the wildcard certificate) and proxies to the app. The app itself works over plain HTTP: in development uvicorn serves HTTP directly, with no nginx and no certificate. Session cookies are `Secure` with the `__Host-` prefix everywhere except `BASE_DOMAIN=localhost` (M1.004, M1.006, M1.014, M3.013).
- **Job queue** (2026-12-11): Celery with Redis as the broker, run natively (Redis in WSL in development, systemd in production), with Celery beat for periodic jobs. The development worker runs on Windows with `--pool=solo` (M1.011).
- **Representative invites** (2026-12-11): no temporary passwords. The admin invites a representative by email; a single-use link lets them set their own password. Admin-initiated resets send the same kind of link (M5.001, M5.003).
- **Public image copies** (2026-12-11): a private stored copy is kept per image; public copies exist only while a photo is published. Hiding a photo (unpublish, archive, copyright removal) deletes its public copies and clears the CDN; bringing it back regenerates them. Drafts are previewed through an admin-only route (M1.031, M1.034, M3.007).
- **Plans and billing** (2026-12-11): deferred. M5.016 and its related tickets stay unscheduled until the owner revisits billing. The plan fields are stored but have no effect.

## Original code layout

This outline documents the paths used during planning. Check the current tree for implementation details.

```
app/
  main.py          app factory, middleware
  config.py        settings from .env
  db.py            engine, session, base model
  hosts.py         host/subdomain resolution
  jobs/            Celery app and tasks (Redis broker)
  storage/         local-disk and S3-compatible storage
  auth/            sessions, passwords, authorization
  models/          SQLAlchemy models
  admin/           admin routers
  public/          public-site routers
  images/          derivatives, EXIF stripping
  tiles/           basemap extraction, historical map tiles
  i18n/            Babel catalogs
  cli.py           command-line tools (Typer)
  templates/       Jinja templates (admin/, public/, email/)
  static/          CSS, minimal JS, vendored MapLibre, fonts, sprites
migrations/        Alembic
scripts/           development tools: dev-db-setup, dev-db-reset, dev-start (runs Procfile.dev)
tests/             unit, integration, e2e (Playwright)
docs/              design, ops, self-hosting
```
