# The basemap

The maps' background (streets, water, place names) comes from OpenStreetMap, as vector tiles in PMTiles files that the site serves itself. Visitors' browsers load the tiles, fonts, sprites and the MapLibre GL JS library from the site or its CDN only, never from a third party.

## Where the tiles come from

[Protomaps](https://docs.protomaps.com/basemaps/downloads) builds the whole world from OpenStreetMap every day and publishes it as one PMTiles file (about 140 GB, zoom 0 to 15) at `https://build.protomaps.com/YYYYMMDD.pmtiles` (`BASEMAP_BUILDS_URL`).

No copy of it is kept. The `pmtiles` program cuts out just the area needed, reading only those parts of the file over HTTP range requests:

| Area | Zoom levels | Size | Time |
| --- | --- | --- | --- |
| A town (Pontiac, Illinois) | 0 to 15 | about 1 MB | a few seconds |
| The whole world, for the overview map | 0 to 6 | about 45 MB | under a minute |

Builds are kept online for about a week, so the code never uses a fixed date. `latest_build` (`app/tiles/basemap.py`) asks for today's build, then the day before, and so on back 10 days.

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

The overview map is shown on the admin dashboard now, and on the homepage later (M5.013). The map settings page draws on it too, until the municipality's own tiles are made. Its file name changes with its content, so the CDN and browsers may keep it for good. The file it replaced is kept until the next refresh, for pages still open on it, and then deleted.

**Refresh** happens on the 2nd of January, April, July and October (Celery beat, `app/jobs/celeryconfig.py`). To refresh by hand, run this on the server:

```sh
.venv/bin/theoldtown basemap overview
```

**After the first deploy**, run `theoldtown basemap overview` once; until then the dashboard says the world map has not been made yet. Run `theoldtown places import` too, for the list new municipalities are found in ([places.md](places.md)).

## If the builds disappear

The fallback is to download one full build once, onto a disk with about 150 GB free, and cut from that file instead:

1. `curl -O https://build.protomaps.com/YYYYMMDD.pmtiles`, using a date that exists.
2. `theoldtown basemap overview --source /path/to/YYYYMMDD.pmtiles` for the overview.
3. Point the tile generation job (M1.027) at the same file.

Another source of PMTiles in the same schema (Protomaps basemap v4) works the same way: set `BASEMAP_BUILDS_URL` to its folder.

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

Each municipality's tiles are cut to its tile areas, up to `TILES_MAX_ZOOM` (15). The admin draws and changes them on the municipality's map settings page (`/municipalities/{id}/map`, `app/admin/map_settings.py`); usually the first one comes from its official outline ([places.md](places.md)). Areas that cross themselves are split where they cross; areas larger than `TILE_AREAS_MAX_KM2` (10,000 km²) in all are refused. Before saving, the page estimates the tiles' size: every tile each area's bounding box touches, from zoom 0 up, times 10 KB (`app/tiles/estimate.py`; Pontiac's 108 tiles came to about 1 MB). Saving changed areas queues the tile generation job once, however many saves follow before it starts.
