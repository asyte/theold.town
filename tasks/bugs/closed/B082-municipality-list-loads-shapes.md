B082: The municipality list retrieves every map boundary and tile area
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/179
Found: 2026-12-22, M1.023

Occurrences:
- 2026-12-22, M1.023. Captured SQL for `GET /municipalities` on the test server with a synthetic municipality containing a 4,001-point boundary and a 4,001-point tile area.

Error Lines:
- The list request ran three statements. Its full municipality query selected both geometries even though the table uses neither. Each geometry was 64,042 bytes as EWKB.

Evidence before the fix:
- `app/admin/municipalities.py:420-435` selects complete Municipality objects for every accessible town and only reads six attributes for the rows.
- `app/models/municipality.py:310-317` maps the tile areas and boundary as ordinary geometry columns.
- `app/templates/admin/municipalities.html:25-36` displays textual fields only.

Known:
- The cost grew with the total number of points across all visible towns, even on a list with no photograph data.

Unknown:
- The size of a typical municipality list with real outlines.

Outcome:
- [B069](B069-municipality-list-photo-count.md) fixed this when it added photo counts. The list selects six municipality fields and the count, with the same access filter and ordering.
- A PostgreSQL integration test gives a municipality a 4,001-point boundary and tile area. It checks that the town appears in the list and that no SQL statement during the request reads either shape, including the header switcher query.
- The test failed when both columns were temporarily added back to the list query and passed with the B069 query.
