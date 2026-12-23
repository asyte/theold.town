# The Old Town: milestones and tasks

This folder breaks [docs/design.md](../docs/design.md) (v0.5) into milestones and tasks. Each task is one file that follows [task_template.md](task_template.md) and is sized to be about one pull request.

## Conventions

- **Milestones:** roadmap phase 1 covers `M1` core platform (admin side), `M1.5` admin improvements and refactors, `M2` public map and `M3` public website and launch. Phases 2–4 are one milestone each: `M4` historical exploration, `M5` tours, representatives and expansion, `M6` augmented reality and 3D. Each milestone has a folder (`M1/` and so on).
- **Task ID:** `M{milestone}.{task:03d}`, for example `M1.017` or `M1.5.001`. Within a milestone, tasks are numbered in a sensible build order and grouped by area (see the tables below).
- **Status:** `Open` or `Closed`. A task is `Closed` once it is done; deferred tasks stay `Open` and say so in their Context. Update the `Status:` line in the task file as work moves. When a task is closed, move its file into its milestone's `closed/` folder (for example `M1/closed/`) and update the links to it in this README and in other tasks.
- **Needs:** task IDs that must be `Closed` first. `none` means the task can start at any time. Each later milestone starts once the previous milestone's final task is done (for example `M3.015`), plus any specific dependencies.
- **Groundwork:** tasks marked *(groundwork)* are not features named in the design doc. They are plumbing or checks that the doc's features depend on (CI, logging, the job queue, the security review and so on). Each says in its Context which feature it supports.
- **Read First:** files that do not exist yet are created by an earlier task (noted in parentheses). If a path changes during implementation, update the later tasks that point to it.
- **Phase gating:** do not pull a later phase's feature forward without updating the design doc.

## Planned code layout

Tasks refer to these paths. M1.001 creates the skeleton.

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

**No Docker** anywhere: development, CI, production and self-hosting all use native installs (PostgreSQL/PostGIS, Redis, Python 3.12 in a `.venv` with pip; systemd and nginx on servers). Development runs natively on Windows 11; WSL2 Ubuntu only hosts Linux-only software (Redis, later Valhalla). Production is Linux, so code must work on both.

Tooling assumed by the tasks (stack is "preliminary" in the design doc, so change it here first if you change it): Python 3.12 in `.venv` (`py -3.12 -m venv .venv` on Windows, `python3.12 -m venv .venv` on Linux), pip with pip-tools pins, ruff, mypy (strict), pytest, pyvips, SQLAlchemy 2 + GeoAlchemy2, Alembic, Typer, Playwright with axe-core.

## Milestones

M1.5 collects follow-up work on the core platform between M1 and M2. Tasks are grouped by area within each milestone.

### M1: Core platform

Roadmap phase 1, part 1 of 3 (admin side). Folder: [M1/](M1/)

**Done when:** The app runs with CI; the admin signs in with email and password and can recover from the CLI; municipalities are created with subdomain, map view and generated tiles; photos are uploaded, described, placed and published under the Historical standards.

**Foundation**

| Task | Title | Needs |
| --- | --- | --- |
| [M1.001](M1/closed/M1.001-repository-scaffold.md) | Repository scaffold and tooling *(groundwork)* | none |
| [M1.002](M1/closed/M1.002-license.md) | Add the open-source licenses | none |
| [M1.003](M1/closed/M1.003-configuration.md) | Configuration and .env handling | M1.001 |
| [M1.004](M1/closed/M1.004-local-dev-environment.md) | Development environment on Windows (no Docker) *(groundwork)* | M1.001 |
| [M1.005](M1/closed/M1.005-database-and-migrations.md) | Database layer and migrations *(groundwork)* | M1.003 M1.004 |
| [M1.006](M1/closed/M1.006-app-skeleton-host-routing.md) | App skeleton and host-based routing | M1.003 |
| [M1.007](M1/closed/M1.007-templates-base-layout.md) | Templates, base layouts and security headers *(groundwork)* | M1.006 |
| [M1.008](M1/closed/M1.008-i18n-scaffolding.md) | Interface translation scaffolding *(groundwork)* | M1.007 |
| [M1.009](M1/closed/M1.009-ci-pipeline.md) | Continuous integration *(groundwork)* | M1.001 M1.005 |
| [M1.010](M1/closed/M1.010-logging-privacy.md) | Logging, error handling and privacy-safe request logs *(groundwork)* | M1.006 |
| [M1.011](M1/closed/M1.011-background-jobs.md) | Background job runner *(groundwork)* | M1.005 |
| [M1.012](M1/closed/M1.012-storage-abstraction.md) | Storage abstraction (local disk and S3-compatible) | M1.003 |

**Authentication and recovery**

| Task | Title | Needs |
| --- | --- | --- |
| [M1.013](M1/closed/M1.013-user-model.md) | User model | M1.005 |
| [M1.014](M1/closed/M1.014-sessions-and-csrf.md) | Sessions and CSRF protection *(groundwork)* | M1.013 M1.006 |
| [M1.015](M1/closed/M1.015-password-sign-in.md) | Password hashing and password sign-in | M1.014 M1.007 |
| [M1.016](M1/closed/M1.016-sign-in-throttling.md) | Sign-in throttling and security events | M1.015 |
| [M1.017](M1/closed/M1.017-authorization-layer.md) | Authorization layer *(groundwork)* | M1.014 |
| [M1.018](M1/closed/M1.018-account-settings.md) | Account settings page | M1.015 M1.016 |
| [M1.019](M1/closed/M1.019-recovery-cli.md) | Admin setup and recovery command-line tools | M1.015 M1.016 |
| [M1.020](M1/closed/M1.020-activity-log.md) | Activity log foundation | M1.013 M1.017 |

**Municipalities and map tiles**

| Task | Title | Needs |
| --- | --- | --- |
| [M1.021](M1/closed/M1.021-admin-panel-shell.md) | Admin panel shell *(groundwork)* | M1.007 M1.008 M1.017 |
| [M1.022](M1/closed/M1.022-municipality-model.md) | Municipality model | M1.005 M1.013 |
| [M1.023](M1/closed/M1.023-municipality-crud.md) | Municipality create and edit in the admin panel | M1.021 M1.022 M1.020 M1.012 |
| [M1.024](M1/closed/M1.024-municipality-host-resolution.md) | Municipality host resolution | M1.022 M1.006 |
| [M1.025](M1/closed/M1.025-basemap-source-and-style.md) | Basemap source, style and fonts (self-hosted) *(groundwork)* | M1.004 M1.012 |
| [M1.026](M1/closed/M1.026-map-view-and-tile-areas.md) | Default map view picker and tile area drawing | M1.023 M1.025 M1.037 |
| [M1.027](M1/closed/M1.027-tile-generation-job.md) | Per-municipality tile generation job | M1.026 M1.011 |
| [M1.028](M1/closed/M1.028-publish-municipality.md) | Publish and unpublish a municipality | M1.024 M1.027 |
| [M1.037](M1/closed/M1.037-municipality-place-lookup.md) | Find a municipality by name and fetch its outline | M1.023 M1.011 |

**Photos and images**

| Task | Title | Needs |
| --- | --- | --- |
| [M1.029](M1/closed/M1.029-photo-data-model.md) | Photograph, image asset, location and source models | M1.022 |
| [M1.030](M1/closed/M1.030-image-upload.md) | Image upload and original storage | M1.029 M1.021 M1.012 |
| [M1.031](M1/closed/M1.031-web-derivatives.md) | Web image copies with EXIF removed | M1.030 M1.011 |
| [M1.032](M1/closed/M1.032-photo-metadata-editing.md) | Photo metadata editing | M1.029 M1.021 M1.020 |
| [M1.033](M1/closed/M1.033-photo-placement-editor.md) | Photo placement editor (subject, camera cone, viewing spot) | M1.032 M1.026 |
| [M1.034](M1/closed/M1.034-publishing-workflow.md) | Publishing workflow and historical standards checks | M1.032 M1.033 M1.031 |
| [M1.035](M1/closed/M1.035-photo-list-and-preview.md) | Admin photo list, preview and cover photo | M1.032 |
| [M1.036](M1/closed/M1.036-image-versions.md) | Restored, colorized and present-day versions | M1.030 M1.031 |

### M1.5: Admin improvements and refactors

Follow-up changes to the M1 admin experience. Folder: [M1.5/](M1.5/)

| Task | Title | Needs |
| --- | --- | --- |
| [M1.5.001](M1.5/closed/M1.5.001-remove-dashboard-world-map.md) | Remove the world map from the admin dashboard | M1.021 M1.025 |
| [M1.5.002](M1.5/closed/M1.5.002-fit-selected-municipality.md) | Fit the dashboard map to the selected municipality | M1.5.001 M1.026 M1.027 M1.037 |
| [M1.5.003](M1.5/closed/M1.5.003-municipality-dashboard-heading.md) | Use the selected municipality's name as the dashboard heading | M1.021 M1.023 |
| [M1.5.004](M1.5/closed/M1.5.004-municipality-photo-navigation.md) | Move Photos into prominent navigation for the selected municipality | M1.021 M1.035 |
| [M1.5.005](M1.5/closed/M1.5.005-photo-filter-panel.md) | Open photo filters in a pop-out panel and apply them together | M1.035 |
| [M1.5.006](M1.5/closed/M1.5.006-photo-status-borders.md) | Show published and unpublished photos together in one grid with color-coded status borders | M1.035 |
| [M1.5.007](M1.5/closed/M1.5.007-photo-status-filter.md) | Filter photos by multiple statuses in the Filter dialog | M1.5.005 M1.5.006 |
| [M1.5.008](M1.5/closed/M1.5.008-municipality-dropdown.md) | Switch municipalities from the admin header dropdown | M1.5.004 |

### M2: Public map

Roadmap phase 1, part 2 of 3. Folder: [M2/](M2/)

**Done when:** A published municipality has a public map on its subdomain with self-hosted tiles, clustered markers, an accessible photo list, address and photo search, and date filters.

**Public map**

| Task | Title | Needs |
| --- | --- | --- |
| [M2.001](M2/M2.001-public-layout.md) | Public site layout and municipality home | M1.028 M1.008 |
| [M2.002](M2/M2.002-public-map-tiles.md) | Public map with the municipality's own tiles | M2.001 M1.027 |
| [M2.003](M2/M2.003-photo-geojson-api.md) | Published photos GeoJSON endpoint | M1.034 |
| [M2.004](M2/M2.004-map-markers-clustering.md) | Map markers, clustering and accessible photo list | M2.002 M2.003 |
| [M2.005](M2/M2.005-local-address-geocoder.md) | Local address geocoder for map search | M1.026 M1.011 M1.029 |
| [M2.006](M2/M2.006-search.md) | Search by address or photo | M2.004 M2.005 |
| [M2.007](M2/M2.007-date-filters.md) | Date and decade filters on the map | M2.004 |

### M3: Public website and launch

Roadmap phase 1, part 3 of 3. Folder: [M3/](M3/)

**Done when:** Photo pages with link previews and a sitemap; flags and copyright claims; policy pages; dashboard and alerts; backups; production; security review; all six MVP acceptance criteria pass for two municipalities; `pontiac.theold.town` is live.

**Public pages**

| Task | Title | Needs |
| --- | --- | --- |
| [M3.001](M3/M3.001-photo-page.md) | Public photo page | M2.001 M1.034 M1.031 |
| [M3.002](M3/M3.002-link-previews-sitemap.md) | Link previews, sitemap and robots.txt | M3.001 |
| [M3.003](M3/M3.003-accessibility-performance.md) | Accessibility and performance pass for public pages *(groundwork)* | M2.004 M3.001 M3.002 M2.006 M2.007 |

**Email and flags**

| Task | Title | Needs |
| --- | --- | --- |
| [M3.004](M3/M3.004-email-sending.md) | Email sending | M1.003 M1.011 |
| [M3.005](M3/M3.005-altcha-captcha.md) | Self-hosted proof-of-work CAPTCHA (ALTCHA) | M1.006 M1.003 |
| [M3.006](M3/M3.006-public-flag-form.md) | Flag model and public "Flag this photo" form | M3.005 M3.001 M3.004 |
| [M3.007](M3/M3.007-copyright-claim-flow.md) | Copyright claims: automatic removal | M3.006 |
| [M3.008](M3/M3.008-flag-review.md) | Flag review in the admin panel | M3.007 M1.020 M1.021 |

**Policy pages**

| Task | Title | Needs |
| --- | --- | --- |
| [M3.009](M3/M3.009-policy-pages.md) | Policy pages with versions | M1.021 M2.001 |
| [M3.010](M3/M3.010-policy-texts.md) | Write the policy texts *(groundwork)* | M1.002 M1.010 M3.003 |

**Operations and launch**

| Task | Title | Needs |
| --- | --- | --- |
| [M3.011](M3/M3.011-dashboard-and-alerts.md) | Dashboard and alerts | M3.008 M1.035 M1.012 |
| [M3.012](M3/M3.012-backups-and-restore.md) | Backups and documented restore | M1.012 M1.011 M3.004 |
| [M3.013](M3/M3.013-production-deployment.md) | Production deployment (native, no Docker) *(groundwork)* | M1.009 M3.012 M1.028 |
| [M3.014](M3/M3.014-security-review.md) | Pre-launch security review *(groundwork)* | M3.013 M3.008 M1.019 |
| [M3.015](M3/M3.015-mvp-acceptance-and-pilot-launch.md) | MVP acceptance and Pontiac pilot launch | M3.009 M3.010 M3.011 M3.014 M3.003 |

### M4: Historical exploration

Roadmap phase 2. Folder: [M4/](M4/)

**Done when:** Albums, timeline, camera-direction arrows, then-and-now, restored and present-day versions with zoom, historical overlays, nearby photos, directions, optional upload check, bulk tools and AI restoration and colorization are live.

**Albums, timeline and versions**

| Task | Title | Needs |
| --- | --- | --- |
| [M4.001](M4/M4.001-album-model-and-editor.md) | Album model and admin editor | M3.015 |
| [M4.002](M4/M4.002-public-album-pages.md) | Public album pages | M4.001 |
| [M4.003](M4/M4.003-timeline.md) | Timeline | M3.015 |
| [M4.004](M4/M4.004-restored-and-present-day-display.md) | Restored and present-day versions on public pages | M3.015 |
| [M4.005](M4/M4.005-photo-zoom-viewer.md) | Photo viewer with zoom | M4.004 |
| [M4.006](M4/M4.006-then-and-now.md) | Then-and-now comparison | M4.004 |
| [M4.007](M4/M4.007-camera-direction-arrows.md) | Camera-direction arrows on the map | M3.015 |

**Historical maps and visitor location**

| Task | Title | Needs |
| --- | --- | --- |
| [M4.008](M4/M4.008-historical-map-processing.md) | Historical map model and tile processing | M3.015 |
| [M4.009](M4/M4.009-historical-map-admin.md) | Historical map management in the admin panel | M4.008 |
| [M4.010](M4/M4.010-public-historical-overlays.md) | Historical map and aerial overlays on the public map | M4.009 |
| [M4.011](M4/M4.011-current-location-nearby.md) | Current location and nearby photos | M3.015 |
| [M4.012](M4/M4.012-directions-to-viewing-spot.md) | Directions to a photo's safe viewing spot | M4.011 |

**Upload check and bulk tools**

| Task | Title | Needs |
| --- | --- | --- |
| [M4.013](M4/M4.013-upload-check.md) | Optional upload check with Google Cloud Vision | M3.015 |
| [M4.014](M4/M4.014-multi-upload.md) | Multi-upload | M3.015 |
| [M4.015](M4/M4.015-bulk-editing.md) | Bulk editing | M4.014 |
| [M4.016](M4/M4.016-csv-import.md) | CSV import | M4.014 |
| [M4.017](M4/M4.017-geojson-import.md) | GeoJSON import | M4.016 |
| [M4.018](M4/M4.018-duplicate-detection.md) | Duplicate detection | M4.014 |
| [M4.019](M4/M4.019-collection-export.md) | Collection export | M4.016 |

**AI restoration**

| Task | Title | Needs |
| --- | --- | --- |
| [M4.020](M4/M4.020-ai-restoration-and-colorization.md) | AI restoration and colorization | M4.004 M4.013 M1.036 |

### M5: Tours, representatives and expansion

Roadmap phase 3. Folder: [M5/](M5/)

**Done when:** Representatives work in their own municipality; tours are optimized and save offline; signs print; the homepage map, translations, GeoJSON download, export/import and a native self-hosting package exist; a second municipality is onboarded. (Plans and billing are deferred.)

**Representatives**

| Task | Title | Needs |
| --- | --- | --- |
| [M5.001](M5/M5.001-representative-accounts.md) | Representative accounts | M3.015 M3.004 |
| [M5.002](M5/M5.002-municipality-scoping.md) | Enforce municipality scoping for representatives | M5.001 |
| [M5.003](M5/M5.003-representative-email-recovery.md) | Emailed recovery for representatives | M5.001 M3.004 |
| [M5.004](M5/M5.004-representative-map-settings.md) | Representative access to map settings | M5.002 |
| [M5.005](M5/M5.005-policy-acceptance.md) | Accept changed terms at sign-in | M5.001 |
| [M5.006](M5/M5.006-undo-representative-changes.md) | Review and undo representatives' changes | M5.002 |
| [M5.007](M5/M5.007-representative-flag-notifications.md) | Flag notifications and review for representatives | M5.002 |

**Walking tours and signs**

| Task | Title | Needs |
| --- | --- | --- |
| [M5.008](M5/M5.008-valhalla-routing-service.md) | Valhalla routing service (native install) *(groundwork)* | M3.013 |
| [M5.009](M5/M5.009-tour-builder.md) | Walking tour model and admin builder | M5.008 M4.001 |
| [M5.010](M5/M5.010-public-tour-page.md) | Public walking tour page | M5.009 |
| [M5.011](M5/M5.011-offline-tours.md) | Save tours for offline use | M5.010 |
| [M5.012](M5/M5.012-printable-signs.md) | Printable QR-code signs | M5.010 |

**Expansion and self-hosting**

| Task | Title | Needs |
| --- | --- | --- |
| [M5.013](M5/M5.013-homepage-map.md) | Homepage map of all municipalities | M3.015 M4.011 M1.037 |
| [M5.014](M5/M5.014-interface-translations.md) | Interface translations | M3.015 |
| [M5.015](M5/M5.015-machine-translation.md) | Machine translation of content | M5.014 M4.013 |
| [M5.016](M5/M5.016-plans-and-bandwidth.md) | Plans, bandwidth tracking and usage notices *(deferred)* | M3.015 M4.013 |
| [M5.017](M5/M5.017-public-geojson-download.md) | Public GeoJSON download | M3.015 |
| [M5.018](M5/M5.018-export-import-bundle.md) | Municipality export and import between hosted and self-hosted sites | M4.019 M4.017 |
| [M5.019](M5/M5.019-self-hosting-package.md) | Self-hosting package (native install) | M3.013 M5.008 |
| [M5.020](M5/M5.020-self-hosting-guide.md) | Self-hosting guide | M5.019 M5.018 |
| [M5.021](M5/M5.021-new-municipality-runbook.md) | New municipality onboarding runbook *(groundwork)* | M5.001 |

**Community**

| Task | Title | Needs |
| --- | --- | --- |
| [M5.022](M5/M5.022-municipality-profile-and-contact.md) | Municipality public profile and contact form | M5.001 M3.004 M3.005 |

### M6: Augmented reality and 3D

Roadmap phase 4 (late stage). Folder: [M6/](M6/)

**Done when:** The manual-alignment camera overlay ships; research on automatic placement, automatic alignment and 3D is reviewed and decided.

**AR overlay**

| Task | Title | Needs |
| --- | --- | --- |
| [M6.001](M6/M6.001-ar-camera-overlay.md) | AR camera overlay with manual alignment | M3.015 M4.006 |
| [M6.002](M6/M6.002-arrive-at-spot-guidance.md) | Guidance to the viewing spot and direction | M6.001 M4.011 |
| [M6.003](M6/M6.003-ar-device-and-accessibility-testing.md) | AR device compatibility and accessibility testing *(groundwork)* | M6.002 |

**Research**

| Task | Title | Needs |
| --- | --- | --- |
| [M6.004](M6/M6.004-automatic-placement-research.md) | Research: location-based automatic placement (three.js and LocAR.js) | M6.003 |
| [M6.005](M6/M6.005-automatic-alignment-research.md) | Research: automatic image alignment | M6.004 |
| [M6.006](M6/M6.006-3d-reconstruction-research.md) | Research: 3D historical reconstruction | M6.004 |

## Decisions

Owner decisions made while planning. They take precedence over earlier wording in the tasks.

- **No Docker** (2026-12-11): native installs everywhere; docs/design.md updated (Stack table, roadmap phase 3).
- **Python environment** (2026-12-11): Python 3.12 in a `.venv` created with `python3.12 -m venv .venv` (`py -3.12 -m venv .venv` on Windows), installed with pip. No uv.
- **Development environment** (2026-12-13, replaces the 2026-12-11 WSL setup): the app, tests, tools, Celery worker and PostgreSQL/PostGIS run natively on Windows 11. WSL2 Ubuntu only hosts Linux-only software: Redis, later Valhalla. Code must work on Windows and Linux; prefer libraries with Windows wheels (pyvips-binary, pyosmium, rasterio) over Linux-only command-line tools (M1.004, M1.011, M1.025, M1.030, M2.005, M4.008, M5.008).
- **Server over client** (2026-12-11): do as much as possible on the server. Exception: visitor location never leaves the phone, and The Old Town never knows where visitors are. Nearby photos are worked out on the phone (also offline); location features are hidden once location is denied or fails (M4.011). Tour routes are generated on the server and downloaded with offline tours; the phone's location (kept in the browser, works offline) shows a "you are here" dot and the next stop (M5.009–M5.011). Uploads are resized only on the server, after a warning, and can be replaced (M1.030, M1.036).
- **JavaScript** (2026-12-11): allowed basically everywhere it helps, not just for the map, sliders and AR. Pages still need accessible alternatives where WCAG requires them (for example the photo list beside the map). docs/design.md (Stack: App) updated.
- **Address search** (2026-12-11): an address query puts a hidden pin at the address and returns the photos around it, sorted by distance from the pin. Geocoding is local, built from OpenStreetMap data (M2.005, M2.006).
- **Licenses** (2026-12-11): code AGPL-3.0-or-later; docs CC BY 4.0; data download CC BY 4.0; the project's own restorations and colorizations CC0 by default. Photos keep their own rights. The data download never includes OpenStreetMap-derived data (2026-12-13). Recorded in docs/decisions/0001-license.md (M1.002).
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
- **Plans and billing** (2026-12-11): deferred. M5.016 stays `Open` but must not be started; plan fields are stored but have no effect.

## Open questions

None at the moment. Smaller choices (hosting providers, basemap source, default radii, IP-location database, second language) are settled inside their tasks.
