# 0001: Licenses

- Status: Accepted
- Date: 2026-12-11 (owner decision); recorded 2026-12-13
- Ticket: [M1.002](https://bardtracker.com/o/21/theold-town#ticket-289303)

## Decision

| What | License |
| --- | --- |
| Code (everything in this repository except `docs/`) | GNU Affero General Public License v3.0 or later (SPDX `AGPL-3.0-or-later`), full text in [`LICENSE`](../../LICENSE) |
| Documentation (`docs/`) | Creative Commons Attribution 4.0 International (CC BY 4.0), full legal code in [`docs/LICENSE`](../LICENSE) |
| Data download (each municipality's photo locations and details as GeoJSON) | CC BY 4.0 |
| Restorations and colorizations made by the project | CC0 1.0 by default (M1.036) |
| Photographs | Not covered. Each photo keeps its own rights, tracked and shown per photo (M1.029) |

Contributions are accepted under the same licenses (inbound = outbound). There is no contributor license agreement.

There are no per-file license headers. The `LICENSE` file at the root covers the whole repository, and `pyproject.toml` carries the SPDX identifier.

## Reasons

- **AGPL, not a permissive license.** The Old Town is meant to be run as one shared hosted service that municipalities join. With a permissive license (MIT, Apache), someone could take the code, improve it and run a closed competing service without giving anything back. Under the AGPL, anyone who runs a modified copy as a website must offer its users the source code of that version (section 13), so improvements return to everyone.
- **It costs municipalities nothing.** A town, library or historical society that self-hosts The Old Town can use, change and run it freely. The only obligation is to publish their changes if they run a modified copy for the public, which a public-interest project should be doing anyway.
- **"Or later".** Choosing `-or-later` lets the code move to future versions of the AGPL published by the Free Software Foundation, for example to fix a problem in the license, without tracking down every past contributor for permission.
- **CC BY 4.0 for docs and data.** Documentation and the data download are meant to be reused as widely as possible, including by archives, researchers and other mapping projects. CC BY needs only attribution and is compatible with almost every other open license.
- **CC0 for the project's own restorations and colorizations.** They are derived from historical photos and add little original authorship. Dedicating them to the public domain avoids adding a new layer of rights on top of the original photo's.
- **Photos are separate.** Photo rights vary (public domain, archive permission, still in copyright), so no project-wide license can cover them. The download leaves out the images for the same reason.

## Obligations this creates

- **Source link.** Every running copy must offer its users the source code of the version it runs. The public footer links to it (M2.001).
- **OpenStreetMap attribution.** Map tiles (Protomaps builds of OpenStreetMap data), local geocoding and walking routes (Valhalla) use OpenStreetMap data under the Open Database License (ODbL). Maps must show "© OpenStreetMap contributors" (M1.025).

## Data download and OpenStreetMap (owner decision, 2026-12-13)

ODbL is a share-alike license: a database derived from OpenStreetMap data must be released under the ODbL. That would conflict with releasing the data download under CC BY 4.0.

So the GeoJSON download contains only data the project and its representatives create: hand-placed photo, camera and viewing-spot locations, dates and descriptions. It never includes data taken from OpenStreetMap, such as municipality outlines fetched from Nominatim (M1.037 records each outline's source in `boundary_source`) or addresses from the local geocoder. Census outlines are US public domain and may be included, but they are not needed in the download.

## Open question: text written by archives (flagged 2026-12-13)

Photo descriptions are sometimes copied from an archive's catalog, and that text may carry the archive's own rights. CC BY 4.0 can only be granted for text the project or its representatives may license. Whether such text is left out of the download or carries its own license per photo is settled in the photo model and export tasks (M1.029 and the GeoJSON export), not here.

## Dependency compatibility

Checked on 2026-12-13 against the current pins (`requirements.txt`, `requirements-dev.txt`) and the Stack table in [design.md](../design.md).

**Compatible, linked into the app.** Permissive licenses are compatible with the AGPL-3.0:

- In use: FastAPI, Starlette, Pydantic, pydantic-settings, AnyIO, annotated-types, typing-extensions, typing-inspection, watchfiles (MIT); uvicorn, Jinja2, MarkupSafe, click, h11, httptools, idna, python-dotenv, websockets (BSD); PyYAML (MIT); opentelemetry-api (Apache-2.0, compatible with GPLv3 and AGPLv3).
- Planned: Celery, Babel, MapLibre GL JS, PMTiles (BSD); argon2-cffi, ALTCHA, three.js (MIT); Google Cloud client libraries (Apache-2.0); pyvips/libvips and psycopg (LGPL, compatible). LocAR.js is expected to be permissive; confirm its license when AR placement is built.
- Dev tools (pytest, ruff, mypy, pre-commit, pip-tools, httpx) are not shipped with the app; all are permissive anyway.

**Separate programs.** These talk to the app over a network or socket and are not combined with it, so their licenses do not affect the app's:

- PostgreSQL (PostgreSQL License) and PostGIS (GPL-2.0-or-later).
- Valhalla (MIT).
- nginx (BSD).
- QGIS (GPL) is used by people to prepare historical maps and is not part of the app.

**Doubtful, recorded for later:**

- **Redis.** Redis moved from BSD to RSALv2/SSPLv1 in 2024 and added AGPLv3 as a third option in Redis 8. We only run it as a separate program (the Celery broker), so this does not affect our code, and self-hosting it is allowed under all three. If its terms become a problem for hosting, Valkey (BSD-3-Clause, a drop-in fork) replaces it with no code changes (M1.011).
- **Hosted AI or translation services** (optional AI restoration, Google Cloud Translation and Vision). Their terms of service, not a software license, govern what may be sent and how outputs may be used. Check them when the engine is chosen (M4.020, M5.015, M4.013), especially that AI-restored output can be released under CC0.
- **New dependencies.** Anything added later must be compatible with AGPL-3.0-or-later. Permissive (MIT, BSD, Apache-2.0, ISC), LGPL, GPL-3.0 and AGPL-3.0 are fine. GPL-2.0-only, SSPL, "Commons Clause" and non-commercial licenses are not, and need an owner decision.
