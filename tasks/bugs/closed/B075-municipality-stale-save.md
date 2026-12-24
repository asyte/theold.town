B075: An older municipality form can undo a saved description
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/176
Found: 2026-12-22, M1.023

Occurrences:
- 2026-12-22, M1.023. Opened the same draft municipality in two Chromium tabs. Saved a description in one and then changed only the state in the other.

Error Lines:
- The first save showed `Saved town history`. After saving `Illinois` in the older tab and reloading, the description was empty.

Evidence before the fix:
- `app/templates/admin/municipality_form.html:67-116` submits the complete profile without a revision.
- `app/admin/municipalities.py:858-888` locks the current row and then assigns all profile fields from the form.

Impact before the fix:
- The second change can silently overwrite unrelated work. The test used one editor and two tabs, with no overlapping transactions.

Outcome:
- The edit form carries a revision of the municipality and the fields the editor can change. Saving compares that revision under the municipality lock. Map updates leave the form valid, and only admin revisions include the subdomain and plan settings.
- A stale or missing revision returns HTTP 409 without changing the profile or activity log. The editor can copy their entries and open the latest profile to reapply them.
- A two-tab Chromium test reproduced the old success redirect and now verifies that the saved description survives and the editor can reapply the state. Integration tests cover missing revisions, cover photo changes, admin and representative edits, and retries after validation errors.
