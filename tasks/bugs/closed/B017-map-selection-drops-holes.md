B017: Selecting a tile area without editing it removes interior rings
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/55
Found: 2026-12-16, M1.026

Occurrences:
- 2026-12-16, M1.026. Load a MultiPolygon with a rectangular hole. Click Change an area and select the exterior without dragging, then inspect the GeoJSON field before saving.

Error Lines:
- In Chromium the polygon went from two rings to one as soon as it was selected.

Evidence before the fix:
- `app/static/js/map-settings.js:38-48,164-191` loads exterior rings and serializes them back as complete polygons.
- `app/static/js/map-settings.js:207-208` calls `save` on select and deselect. The M1.026 outcome promises to preserve unchanged shapes at full precision.

Known:
- Reproduced with the shipped JavaScript, MapLibre and Terra Draw in an isolated browser. Selection alone rewrites the form. Saving at that point fills an excluded area and can trigger tile regeneration.

Outcome:
- The editor compares the completed outer rings with the last drawing before it rewrites the GeoJSON. Selecting and deselecting an area updates the Delete button and leaves the original text intact.
- A Chromium regression test checks the field after selection and deselection, verifies the saved geometry in PostGIS at full precision and checks that no tile job is queued. It also covers selecting and deleting an area pasted with extra coordinate digits.
- As in M1.026, actual drawing edits still use the outer rings. This fix cannot restore holes lost in earlier saves.
