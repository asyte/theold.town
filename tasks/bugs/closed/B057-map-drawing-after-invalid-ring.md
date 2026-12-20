B057: Invalid GeoJSON stops subsequent map drawings from reaching the form
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/135
Found: 2026-12-19, M1.026

Occurrences:
- 2026-12-19, M1.026. With the map ready, paste `{"type":"Polygon","coordinates":[[-88,40],[-88,41],[-87,40],[-88,40]]}` in the GeoJSON field, then leave the field. Use Draw an area to complete a new square.

Error Lines:
- Chromium reported `number -88 is not iterable`. The GeoJSON field kept the malformed text despite the completed drawing.

Evidence before the fix:
- `app/static/js/map-settings.js:47,167-181` treats the outer array as a valid ring and sets `loading` before unpacking positions. An exception skips the reset.
- `app/static/js/map-settings.js:196-204` skips subsequent writes while `loading` remains true.

Known:
- Two isolated Chromium checks used the shipped template, MapLibre, Terra Draw and a local empty style. Starting with a blank field and drawing the same square produced a MultiPolygon. The malformed example lacks one level of array nesting.

Outcome:
- The editor checks every ring and its longitude and latitude values before clearing the map. An invalid paste keeps the previous drawing and the pasted text. The field reports how to recover in place of the tile estimate. Clearing the field still clears the map.
- Loading now resets in a `finally` block. Correcting the text or changing the drawing clears the field error and updates the estimate.
- The Chromium regression test reproduced the original failure. It now draws a square after the malformed Polygon, deletes that square after a partially invalid MultiPolygon, and corrects a JSON syntax error by hand, all without reloading.
