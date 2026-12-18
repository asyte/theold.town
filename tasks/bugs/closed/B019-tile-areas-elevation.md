B019: Tile areas with elevation pass validation but fail to save
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/57
Found: 2026-12-16, M1.026

Occurrences:
- 2026-12-16, M1.026. Enter `{"type":"Polygon","coordinates":[[[-88.64,40.87,2],[-88.62,40.87,2],[-88.62,40.89,2],[-88.64,40.87,2]]]}` in the GeoJSON field with center `(-88.63, 40.88)` and zoom 12.

Error Lines:
- PostGIS reports `Geometry has Z dimension but column does not`.

Evidence before the fix:
- `app/places/boundary.py:97-104,124-145` checks the first two ordinates but preserves the third.
- `app/admin/map_settings.py:390-396` writes that geometry to the two-dimensional `tile_areas` column defined in `app/models/municipality.py:309`.

Known:
- Reproduced by casting the actual geometry returned by `clean_outline` to the destination column type in a read-only PostGIS query. The editor should save a supported shape or return a clear validation message.

Unknown:
- Whether imported official outlines also carry elevation values.

Outcome:
- `clean_outline` uses PostGIS `ST_Force2D` before repairing, merging or buffering polygons. Drawn tile areas and imported boundaries keep longitude and latitude and discard elevation.
- Map settings integration tests reproduced HTTP 500 for both Polygon and MultiPolygon input with elevation. They check that the form saves successfully and that PostGIS stores the same footprint in two dimensions.
