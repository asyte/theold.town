B015: The photo list can show a complete draft that fails present-day version checks
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/53
Found: 2026-12-16, M1.036

Occurrences:
- 2026-12-16, M1.036. Use a complete draft with a present-day version missing its sharing confirmation, as can happen with a pre-migration row. Check the badge, apply Any missing requirement, then try publishing.

Error Lines:
- The list says “None missing” and filters the draft out. Publishing returns 422 with “Record the date, credit, rights and sharing confirmation for image 2.”

Evidence before the fix:
- `app/admin/photo_list.py:59-135,179-181,215-223` has no predicate for incomplete present-day versions.
- `app/admin/photo_publication.py:123-139` requires their date, credit, rights and confirmation. Migration `59a756dc1fe3` adds nullable confirmation fields without backfilling existing assets.

Known:
- The compiled list query omits the version checks. An isolated publication check for the same case reported only the present-day requirement. The current upload form validates these fields for new versions.

Unknown:
- How many pre-existing or imported versions have incomplete metadata.

Outcome:
- The photo list shows “Present-day photo details” when any present-day version lacks a capture date, nonblank credit, rights status, confirming user or confirmation time. The badge, the dedicated filter and “Any missing requirement” use the same check.
- PostgreSQL integration tests check that incomplete drafts appear in both filters and fail publication. After each missing field is restored, the badge clears, both filters exclude the draft and publication succeeds.
- Existing images and sharing confirmations are unchanged.
