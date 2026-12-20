# Places and outlines

A new municipality is found by typing its name. Picking it fetches its official outline, which becomes its first map tile area and sets its default view, so the town's map is ready before anyone draws anything (M1.037).

## The list of US places

Suggestions come from a copy of the US Census Bureau's [Gazetteer files](https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html), kept in the database's `place` table. Nothing is sent anywhere while the admin types.

| File | What is kept |
| --- | --- |
| Places | Every incorporated place (city, village, borough, town...) and census-designated place (CDP) |
| County subdivisions | Townships, charter townships, New England and New York towns, Maine plantations and the like. Statistical divisions (CCDs) and subdivisions that only repeat a place are left out |
| Counties | Only their names, for the subdivisions' labels |

That is about 53,000 places. The files are in the public domain.

**Load or refresh the list** on the server. It downloads about 3 MB and replaces the table in one transaction, so it is safe to run again:

```sh
.venv/bin/theoldtown places import
```

The Census publishes new files each year (around September). Run the command once after the first deploy and once a year after that. Use `--year 2025` to download a specific year.

Use `--from FOLDER` for files already downloaded. Keep the Census filenames, such as `2025_Gaz_place_national.zip`. The command picks the newest year with all three files (`place`, `cousubs` and `counties`). You can mix ZIPs and unpacked `.txt` files. If both exist for the same year and category, the ZIP wins. If no year has all three files, the command stops and leaves the current list unchanged.

Before replacing the list, the importer checks that all three files have the required columns and usable rows. Each GEOID must contain exactly 7 ASCII digits for places, 10 for county subdivisions or 5 for counties. Keep leading zeros when preparing local files. Every township or town the importer keeps must have a matching county name.

If a check fails, the command reports the problem and leaves the current list unchanged. Use complete national files. A file cut short between valid rows can still pass these checks.

Until the list is loaded, the search finds nothing. Outside the US the list isn't used.

## Outlines

The outline is fetched once, when the admin picks a place, and only for the admin:

1. **TIGERweb** (`TIGERWEB_URL`), the US Census map service, by the place's Census ID (GEOID). Public domain.
2. **Nominatim** (`NOMINATIM_URL`), OpenStreetMap's search, if TIGERweb has no outline or does not answer. A single search by name and state requests the best match and its outline together. If the match has no polygon, the admin can draw the tile area by hand.

Outside the US, the admin's Search button asks Nominatim once, and picking a result asks Nominatim for that result's outline. Nominatim's [usage policy](https://operations.osmfoundation.org/policies/nominatim/) forbids autocomplete on its free server and asks for at most one request a second, so it is never queried while typing. A self-hoster with heavy use should point `NOMINATIM_URL` at their own Nominatim.

Each request carries only the place's ID or name and identifies itself as `TheOldTown (+https://theold.town)`. No visitor's request ever causes one.

Outlines from Nominatim are OpenStreetMap data, under the [Open Database License](https://www.openstreetmap.org/copyright). `boundary_source` records where each outline came from. Like other OpenStreetMap-derived data, they stay out of the project's own data downloads ([decisions/0001-license.md](../decisions/0001-license.md)).

## What the outline sets

| Setting | From the outline |
| --- | --- |
| `boundary` | The outline, repaired by PostGIS (`ST_MakeValid`) into one MultiPolygon |
| `tile_areas` | The outline plus `OUTLINE_BUFFER_METRES` (200 m) all round, so streets along the edge are not cut off |
| `default_center`, `default_zoom` | The view that fits the outline in an 800 x 500 pixel map |
| `tiles_status` | `pending` until the queued tile generation job starts. Map settings shows progress and loads the completed basemap. |

An outline larger than `OUTLINE_MAX_KM2` (10,000 km²) is more likely a wrong match (a county, a region) than a town, so it is not used. When no outline is found or the services don't answer, the form says so: the municipality is created without one, and its tile area is drawn by hand on its map settings page (`/municipalities/{id}/map`, linked from its edit page as "Map settings"). That page also adjusts an outline's tile area and view later ([basemap.md](basemap.md#a-municipalitys-tile-areas)).

The first tile area, including the margin, must fit the same `TILE_AREAS_MAX_KM2` limit as areas drawn by hand (10,000 km² by default). If it exceeds that limit, the form offers manual drawing and no tile job is queued at creation.

The same manual option appears if the cleaned outline or its buffered tile area exceeds 5,000,000 GeoJSON characters. When deploying behind a reverse proxy, allow request bodies of at least 16,048,576 bytes on the admin host for `POST /municipalities/new` and `POST /municipalities/{id}/map`. This accommodates URL encoding of the geometry and 1 MiB for the other fields.
