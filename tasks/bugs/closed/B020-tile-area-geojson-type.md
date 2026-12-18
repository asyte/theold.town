B020: An invalid GeoJSON type crashes the map editor
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/58
Found: 2026-12-16, M1.026

Occurrences:
- 2026-12-16, M1.026. Enter `{"type":[],"coordinates":[]}` in the tile areas GeoJSON field and save the map settings.

Error Lines:
- `TypeError: unhashable type: 'list'` prevents a normal validation response.

Evidence before the fix:
- `app/places/boundary.py:82-85,124` checks set membership before verifying that the type is a string.
- `app/admin/map_settings.py:142-157,202-204,373-377` repeats the check when estimating the size on the error page.

Known:
- Reproduced in both the outline validator and the size estimate. Handling only the validator would leave the error page vulnerable to the same exception.
- The TIGERweb and Nominatim lookup code checked the type before passing the geometry to the validator. A mocked Nominatim response with a list or object type raised the same exception there.

Outcome:
- The outline validator, place lookups and map editor share a check that accepts only the strings `Polygon` and `MultiPolygon` as geometry types. The editor uses it before estimating tile size and restores the saved areas when the submitted type is unusable.
- Regression tests reproduced HTTP 500 for both list and object types. They now verify HTTP 400 with a tile areas field error, the saved map and areas still shown, no change in PostGIS and no tile job queued.
