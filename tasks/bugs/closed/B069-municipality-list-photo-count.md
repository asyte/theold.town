B069: The municipality list never shows how many photos each municipality has
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/171
Found: 2026-12-21, M1.023

Occurrences:
- 2026-12-21, M1.023. Code review of the municipality list (`/municipalities`).

Error Lines:
- The Photos column reads "Not counted yet" for every municipality, whatever photos it has: the template prints the text unconditionally.

Evidence before the fix:
- `app/templates/admin/municipalities.html:1-2` says the count waits for the photo table (M1.029). `app/templates/admin/municipalities.html:30-34` still prints the placeholder.
- `app/admin/municipalities.py:425-436` builds the rows without a count. M1.029 is closed, and `Photograph.municipality_id` exists (`app/models/photo.py:178`).
- M1.023 planned the placeholder (`tasks/M1/closed/M1.023-municipality-crud.md:19`). No open task replaces it.

Known:
- Display only: nothing else reads the column.

Outcome:
- The Photos column shows one total for each municipality across all photo statuses, formatted in the page's locale. The placeholder was removed from the template and translation catalog.
- The list selects only the displayed fields and counts photograph IDs in one grouped query. A left join keeps municipalities with zero photos. The existing access filter and sort order still apply.
- The PostgreSQL integration test reproduced the placeholder before the fix. It now checks the rows in alphabetical order for a municipality with an archived photo, one with no photos and one with a draft and a published photo.
