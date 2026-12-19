B044: A municipality’s first tile job can exceed the map editor’s area limit
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/82
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. Use the default 200 m buffer and 10,000 km² limits. Confirm a rectangular outline with southwest corner `(-89.20, 40.40)` and northeast corner `(-88.09, 41.36)`. Compare the initial area with the same shape entered manually in Map settings.

Error Lines:
- The 9,974.10 km² outline passed the creation check. Its buffered tile area measured 10,054.30 km², above the editor’s 10,000 km² limit.

Evidence before the fix:
- `app/admin/municipalities.py` checked the unbuffered outline, saved the larger tile area and queued it.
- `app/admin/map_settings.py:306-335` checks the final area for newly submitted shapes against `TILE_AREAS_MAX_KM2`.

Known:
- A read-only PostGIS check reproduced the measurements and the creation eligibility result. The discrepancy could also occur when the tile cap was lower than the outline cap.

Outcome:
- Preview and submission check the official outline against `OUTLINE_MAX_KM2` and the buffered tile area against `TILE_AREAS_MAX_KM2`. If the tile area is too large, the admin can create the draft without an outline and draw a smaller area in Map settings.
- PostGIS integration tests cover the reported rectangle with the default margin and with no margin and a lower tile limit. They verify that direct submission is refused and manual creation queues no tile job.
