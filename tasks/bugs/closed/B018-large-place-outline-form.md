B018: Large accepted outlines cannot be submitted when creating a municipality
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/56
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. Use a closed 40,000-vertex circle centered at `(-88.63, 40.88)` with radius 0.05 degrees and coordinates rounded to six decimals. Pick that place, then submit the prefilled form.

Error Lines:
- The encoded outline field alone took 1,230,426 bytes, exceeding the 1,048,576-byte form limit and triggering HTTP 413 `Request body too large`.

Evidence before the fix:
- `app/places/boundary.py:31,109-129` allows up to five million characters of outline text. `app/admin/municipalities.py:615-632` passes the cleaned outline to the form.
- `app/templates/admin/municipality_form.html:67-73` posts the outline as a hidden field. `app/auth/middleware.py:25,45,77` rejects the oversized URL-encoded form before the save handler.

Known:
- The sample passed PostGIS cleanup and the municipality size check at 73.515 km². Its 910,378 characters expand during form encoding. Users can be shown a usable outline with no way to submit it. The map editor also posts geometry this way.

Unknown:
- How many real place outlines exceed the encoded limit.

Outcome:
- The creation and map settings forms accept up to 15,000,000 extra bytes for URL encoding one GeoJSON field. The remaining fields retain the 1 MiB limit. The CSRF middleware and FastAPI enforce the total size. The reverse proxy requirement is documented in `docs/ops/places.md`.
- If either the cleaned outline or its buffered tile area exceeds five million characters, the prefilled form explains how to create the municipality and draw the area by hand.
- A PostGIS regression test reproduced the 413, then verified that the 40,000-vertex circle survives creation and a map view change without another tile job. It uses a zero buffer to keep both submissions over 1 MiB. Other tests cover the manual fallback, CSRF and request limits.
