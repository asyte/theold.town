# The basemap

The maps' background (streets, water, place names) comes from OpenStreetMap, as vector tiles in PMTiles files that the site serves itself. Visitors' browsers load the tiles, fonts, sprites and the MapLibre GL JS library from the site or its CDN only, never from a third party.

## Where the tiles come from

[Protomaps](https://docs.protomaps.com/basemaps/downloads) builds the whole world from OpenStreetMap every day and publishes it as one PMTiles file (about 140 GB, zoom 0 to 15) at `https://build.protomaps.com/YYYYMMDD.pmtiles` (`BASEMAP_BUILDS_URL`).

By default the site keeps no copy of it. The `pmtiles` program cuts out just the area needed, reading only those parts of the file over HTTP range requests:

| Area | Zoom levels | Size | Time |
| --- | --- | --- | --- |
| A town (Pontiac, Illinois) | 0 to 15 | about 1 MB | a few seconds |
| The whole world, for the overview map | 0 to 6 | about 45 MB | under a minute |

Builds stay online for about a week. For online discovery, `latest_build` (`app/tiles/basemap.py`) checks today in UTC and the nine preceding days, newest first.

## Terms

- **The data** is © OpenStreetMap contributors, under the [Open Database License](https://www.openstreetmap.org/copyright). Protomaps distributes the build as an ODbL Produced Work. Every map must credit OpenStreetMap, and every map here does: the style's source carries the attribution, and MapLibre shows it in the map's corner.
- **The builds** are offered for copying, not for serving to visitors: Protomaps discourages hotlinking to them. The site only cuts areas from a build and stores them in its own storage; browsers never read the build.
- **The style** comes from the [Protomaps basemap](https://github.com/protomaps/basemaps) package ("light" flavor): its code is BSD-3-Clause and its design CC0 (`app/static/map/LICENSE.md`).
- **The sprites** are derived from Mapzen's MIT-licensed icons (`app/static/map/sprites/LICENSE.md`).
- **The fonts** are Noto Sans glyphs, under the SIL Open Font License (`app/static/map/fonts/OFL.txt`).
- **MapLibre GL JS and pmtiles.js** are BSD-3-Clause (their `LICENSE` files in `app/static/vendor/`).
- **Terra Draw** and its MapLibre adapter, the drawing tools of the map settings page, are MIT (`app/static/vendor/terra-draw-*/LICENSE`).

## What is kept

| File | Where | Made by |
| --- | --- | --- |
| World overview map, zoom 0 to 6 | `_site/tiles/overview-{hash}.pmtiles`, public | `theoldtown basemap overview`, and the job `app.tiles.refresh_overview_map` |
| Which overview file is current | `_site/tiles/overview.json`, public | the same |
| Each municipality's tiles | `{municipality}/tiles/`, public | the tile generation job (M1.027) |

The admin panel uses the overview to show a new municipality's official outline and as the background on the dashboard and in Map settings until the municipality has its own tiles. The homepage will use it later (M5.013). The file name changes with its content, so the CDN and browsers may keep it for good. Pages still open on the previous file can use it until a refresh publishes different content again.

The dashboard fits the selected municipality's official outline, or its saved tile areas if the outline is missing. It can show the outline alone before any tiles are available. With no selection or no usable area, the dashboard omits the map. Panning and zooming on the dashboard leave the saved default view intact.

**Refresh** happens on the 2nd of January, April, July and October (Celery beat, `app/jobs/celeryconfig.py`). To refresh by hand, run this on the server:

```sh
.venv/bin/theoldtown basemap overview
```

The command and every worker publishing to the same storage must connect to the same PostgreSQL database, even with a local source file. Refreshes can extract maps concurrently. A PostgreSQL advisory lock makes each publisher wait for the previous one to finish uploading its archive, switching the manifest and deleting expired files.

If deletion fails, the new map is already live. The manifest lists expired files in `pending_deletions`. The worker retries automatically. You can also rerun `theoldtown basemap overview` after resolving the storage error. Even a refresh with identical content retries cleanup. Each refresh protects both the current and previous files, including any file it reuses.

The overview manifest records the source build date in `build_day` and the UTC refresh time in `made_at`. When you pass a file or URL with `--source`, keep the original `YYYYMMDD.pmtiles` filename. If the name does not match or the date is invalid, `build_day` is `null` and the command reports an unknown date.

**After the first deploy**, run `theoldtown basemap overview` and check the build date in its output. Run `theoldtown places import` to load the [list of places](places.md). To verify the overview, open **Municipalities → New municipality** and choose a place with an official outline. Check that the outline appears over the map. You can leave without saving.

## If the builds disappear

Use a saved full world build to keep generating maps during an outage. A local build can be older than the ten-day online search window.

1. While a build is available, save it to a disk with about 150 GB free using `curl -fO https://build.protomaps.com/YYYYMMDD.pmtiles` (`curl.exe` in Windows PowerShell). Substitute the actual build date and keep the original filename. Each worker needs read access to the file.
2. Set the absolute path in the worker's and CLI's `.env`, for example `BASEMAP_LOCAL_FILE=/srv/maps/20251215.pmtiles` on Linux or `BASEMAP_LOCAL_FILE=D:/maps/20251215.pmtiles` on Windows. Restart the workers.
3. Run `theoldtown basemap overview` and check the reported build date. Both basemap commands and both tile generation jobs now use the file without contacting the build server. An explicit `--source` overrides it for one command.
4. Run `python -m app.jobs enqueue app.tiles.maintain_municipality_tiles` to pick up pending jobs. To retry a failed municipality immediately, run `python -m app.jobs enqueue app.tiles.generate_municipality_tiles MUNICIPALITY_ID` with its UUID. Check for “Map tiles are ready.” on Map settings.

The filename must be a valid `YYYYMMDD.pmtiles` because periodic refreshes compare it with the active build date. A missing or invalid local file causes an error. Existing maps stay available. To resume online discovery, clear `BASEMAP_LOCAL_FILE` and restart the workers.

For an online mirror, set `BASEMAP_BUILDS_URL` to its folder. The mirror must serve Protomaps basemap v4 archives with dated filenames in the search window and support HEAD and HTTP range requests.

## The CDN

With S3 storage, tiles are read from `CDN_BASE_URL`. That is another origin than the site's pages, so:

- the CDN must allow range requests from the site's origins with CORS (`GET` and `HEAD`, the `Range` request header, and `Content-Length`, `Content-Range` and `ETag` exposed): see M3.013;
- pages with a map allow that origin in their Content Security Policy's `connect-src` (`map_page_headers`, `app/security_headers.py`).

With local storage, the app serves tiles itself at `/media/`, with range requests.

## Tools

- `python scripts/install-pmtiles.py` installs the `pmtiles` program, a pinned release checked against its SHA-256, into `.venv` (`PMTILES_BIN` points elsewhere if needed). Production and CI run it as part of setup.
- `theoldtown basemap extract OUT --bbox=W,S,E,N [--max-zoom 15]` cuts an area into a file, to try one out (`--region area.geojson` for a polygon).
- `python scripts/vendor-map-assets.py` moves MapLibre, pmtiles.js, Terra Draw, the fonts, sprites and style to new versions. Change the version pins and checksums in `scripts/mapvendor.py`, run it (it needs Node.js, for the style only), change the versioned folders in `app/templates/components/map.html`, look at a map, and commit the output.

The style is the Protomaps "light" flavor with English labels. Points of interest and house numbers are left off (`REMOVED_LAYERS`), since photo markers will sit on top of the map.

## A municipality's tile areas

The admin draws tile areas on Map settings (`/municipalities/{id}/map`). Usually the first comes from the municipality's official outline. The page splits self-intersecting areas and refuses a total area larger than `TILE_AREAS_MAX_KM2` (10,000 km² by default). The size estimate counts regional and detailed tiles separately because regional tiles tend to contain more data. [Place lookup](places.md)

Saving changed areas queues `app.tiles.generate_municipality_tiles`. The worker cuts a regional extract through zoom 9, using a half-degree margin around the areas' bounds. It cuts the drawn polygons from zoom 10 through `TILES_MAX_ZOOM` (15 by default). `pmtiles merge` combines the two extracts into one verified archive. For a maximum zoom of 9 or lower, the regional extract is the whole archive.

Map settings displays the generation status and opens the active archive when one is available. The worker uploads to `tiles/basemap-{hash}.pmtiles` under the municipality's permanent storage key, then switches the active file in the database. If regeneration fails, the page keeps using the previous archive. Replaced files stay available for at least 24 hours so that open maps can keep reading them.

For unchanged areas, a refresh requires a newer build, even after a failure or worker restart. If the source is older or has the same date, the worker marks the existing map ready and leaves its archive in place. After an area edit, the worker can rebuild from the same source on the first attempt or a retry.

Celery beat queues `app.tiles.maintain_municipality_tiles` hourly. It queues pending jobs, recovers interrupted generation and deletes expired files. It also checks for a newer build every `TILES_REFRESH_DAYS` (30 by default). Set that to `0` to disable periodic refreshes. On the first deployment with this worker, run `python -m app.jobs enqueue app.tiles.maintain_municipality_tiles` to queue existing pending municipalities immediately.
