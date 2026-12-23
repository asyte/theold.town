B069: The municipality list never shows how many photos each municipality has
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/171
Found: 2026-12-21, M1.023

Occurrences:
- 2026-12-21, M1.023. Code review of the municipality list (`/municipalities`).

Error Lines:
- The Photos column reads "Not counted yet" for every municipality, whatever photos it has: the template prints the text unconditionally.

Evidence:
- `app/templates/admin/municipalities.html:1-2` says the count waits for the photo table (M1.029). `app/templates/admin/municipalities.html:30-34` still prints the placeholder.
- `app/admin/municipalities.py:425-436` builds the rows without a count. M1.029 is closed, and `Photograph.municipality_id` exists (`app/models/photo.py:178`).
- M1.023 planned the placeholder (`tasks/M1/closed/M1.023-municipality-crud.md:19`). No open task replaces it.

Known:
- Display only: nothing else reads the column.

Unknown:
- Which photos to count: all of them, or published and drafts separately.

Next Steps:
- Count each municipality's photos in the list query (one grouped count), show the number, and remove the placeholder string from the catalogs. Test the column with no photos and with some.
