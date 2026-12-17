B016: Overlapping tile areas leave gaps instead of combining coverage
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/54
Found: 2026-12-16, M1.026

Occurrences:
- 2026-12-16, M1.026. In Map settings draw rectangles from `(-88.64, 40.87)` to `(-88.62, 40.89)` and from `(-88.63, 40.88)` to `(-88.61, 40.90)`. Save and check the shared area.

Error Lines:
- `ST_Contains` returned false at `(-88.625, 40.885)`, a point inside both rectangles.

Evidence before the fix:
- `app/places/boundary.py:42-54` runs `ST_MakeValid` on the whole MultiPolygon.
- `app/admin/map_settings.py:306-335,390-393` saves the repaired geometry. M1.027 calls for the union of the selected areas.

Known:
- Reproduced in PostGIS using `clean_outline` with a zero buffer. The repair removed the overlap. A second rectangle entirely inside the first also produced a hole. This changes the geometry sent for detailed tile extraction.

Unknown:
- How many existing saved shapes contain unintended holes.

Outcome:
- PostGIS repairs each polygon separately and unions the resulting surfaces before measuring or buffering the outline. Overlapping valid polygons no longer trigger the warning about an area crossing itself.
- Map settings integration tests compare the saved geometry with the expected union and distinguish a nested polygon from an explicit interior ring. Existing tests cover disjoint areas and self-intersections.
- Previously saved areas are unchanged. An admin can redraw a missing area to restore coverage. Filling every existing hole would also remove intentional exclusions.
