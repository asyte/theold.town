B082: The municipality list retrieves every map boundary and tile area
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/179
Found: 2026-12-22, M1.023

Occurrences:
- 2026-12-22, M1.023. Captured SQL for `GET /municipalities` on the test server with a synthetic municipality containing a 4,001-point boundary and a 4,001-point tile area.

Error Lines:
- The list request ran three statements. Its full municipality query selected both geometries even though the table uses neither. Each geometry was 64,042 bytes as EWKB.

Evidence:
- `app/admin/municipalities.py:420-435` selects complete Municipality objects for every accessible town and only reads six attributes for the rows.
- `app/models/municipality.py:310-317` maps the tile areas and boundary as ordinary geometry columns.
- `app/templates/admin/municipalities.html:25-36` displays textual fields only.

Known:
- The cost grows with the total number of points across all visible towns. This waste occurs even on a list with no photograph data. B069 separately tracks the missing photo counts.

Unknown:
- The size of a typical municipality list with real outlines.

Next Steps:
- Select just the required columns or use `load_only`. Preserve ordering and scope. Check that the list query omits the spatial columns even for towns with detailed outlines.
