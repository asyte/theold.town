B075: An older municipality form can undo a saved description
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/176
Found: 2026-12-22, M1.023

Occurrences:
- 2026-12-22, M1.023. Opened the same draft municipality in two Chromium tabs. Saved a description in one and then changed only the state in the other.

Error Lines:
- The first save showed `Saved town history`. After saving `Illinois` in the older tab and reloading, the description was empty.

Evidence:
- `app/templates/admin/municipality_form.html:67-116` submits the complete profile without a revision.
- `app/admin/municipalities.py:858-888` locks the current row and then assigns all profile fields from the form.

Known:
- The second change can silently overwrite unrelated work. The test used one editor and two tabs, with no overlapping transactions.

Unknown:
- Whether the editor should merge disjoint changes or ask the user to review both versions.

Next Steps:
- Compare the editable profile with the version originally displayed before assigning fields. Keep user input on conflict. Test a description changed in one tab and a state changed in another.
