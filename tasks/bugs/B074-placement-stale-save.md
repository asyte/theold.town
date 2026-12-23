B074: Saving an older placement form erases newer photo coordinates
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/192
Found: 2026-12-22, M1.033

Occurrences:
- 2026-12-22, M1.033. Opened an unplaced draft in two Chromium tabs. Saved a subject in the first tab, then entered only the accuracy in the older tab and saved it.

Error Lines:
- The first save showed latitude `40.88` and longitude `-88.625`. After the second save, both subject fields were blank and accuracy was `20.0`. Both tabs reported “Placement saved.”

Evidence:
- `app/templates/admin/photo_placement.html:25-26,67-91` submits the entire placement without identifying which revision was opened.
- `app/admin/photo_placement.py:146-164` locks the draft during submission and accepts the older values without comparing them to the saved placement.
- `app/admin/photo_placement.py:110-123` assigns every point and angle, including blank points as `None`.

Known:
- The row lock serializes requests but cannot distinguish an intentional clear from a field that was blank when the tab opened. This can also remove a subject needed for publication. B048 covers the separate metadata editor.

Unknown:
- Whether to offer a merge when two editors change different fields.

Next Steps:
- Compare a placement revision under the photo lock, including the initial state with no location row. Preserve the submitted coordinates on a conflict and test two open tabs plus an intentional clear.
