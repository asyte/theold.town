B058: An out-of-range longitude crashes the map validation page
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/136
Found: 2026-12-19, M1.026

Occurrences:
- 2026-12-19, M1.026. Paste a polygon with a longitude of `1e309` into Map settings and submit with an otherwise valid view.

Error Lines:
- The submission returned HTTP 500. The estimate raised `OverflowError: cannot convert float infinity to integer` while rendering the form error.

Evidence before the fix:
- `app/admin/map_settings.py:311-320,381-385` rejects the coordinates but retains a recognized polygon type on the error page.
- `app/admin/map_settings.py:156-165,207` estimates the rejected geometry. `app/tiles/estimate.py:24` rounds the out-of-range tile index with `math.floor`.

Known:
- A local authenticated request in a rolled-back test database transaction returned 500. A separate check of the estimator also failed for a 320-digit integer. B020 covered invalid geometry types.

Outcome:
- Map settings checks polygon coordinates with the same validator used before PostGIS repair. A rejected longitude leaves the pasted GeoJSON in the field for correction and the page skips the tile estimate.
- The integration test reproduced HTTP 500 for `1e309` and a 320-digit integer, and a misleading estimate for `181`. All three now return HTTP 400 with a tile areas field error. The saved map and activity log stay unchanged and no tile job is queued.
