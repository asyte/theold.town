B081: Each admin thumbnail loads the municipality list, map geometry and photo text
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/196
Found: 2026-12-22, M1.035

Occurrences:
- 2026-12-22, M1.035. In Chromium, fetched a draft thumbnail three times with a SQLAlchemy query listener on the test server. The municipality had a synthetic boundary and tile area with 4,001 points each.

Error Lines:
- Three HTTP 200 responses of 152 bytes each ran nine SQL statements. Three queried the switcher choices and three selected both map geometry and the photograph text. Each shape measured 64,042 bytes with `octet_length(ST_AsEWKB(...))`.

Evidence before the fix:
- `app/main.py:70-73` and `app/admin/shell.py:57-71,85-97` load and format municipality options even for image responses.
- `app/admin/photos.py:81-98,261-279` loads three complete entities for the original dependency. The thumbnail response needs only identifiers, storage information and access checks.
- `app/admin/photo_list.py:35` allows 25 rows and `app/templates/admin/photos.html:46-47` requests thumbnails as they come into view.

Known:
- For 25 loaded thumbnails of this town, the two repeated shapes alone represent 3,202,100 bytes of EWKB data. This estimate uses the fixture geometry sizes. Actual network traffic depends on the database driver and data. Neither the switcher nor the map is rendered by the image route.

Unknown:
- The distribution of geometry sizes and storage latency on deployed sites.

Outcome:
- Admin image and permission document streams skip the municipality switcher. Pages still load it.
- After authentication, one query checks access and returns the municipality storage namespace, the asset ID and either the photograph ID for a thumbnail or the storage key for a full image. A version must belong to the requested photograph and the photograph must still have an original.
- Integration tests inspect the SQL and returned bytes for original and version thumbnails and full images. During a move, the destination municipality's representative can read the thumbnail in the old folder and the former municipality's representative gets a 404.
