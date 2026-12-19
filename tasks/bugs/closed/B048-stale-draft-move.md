B048: Saving a stale draft can reverse a municipality transfer and erase newer edits
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/126
Found: 2026-12-19, M1.032

Occurrences:
- 2026-12-19, M1.032. Open the same draft without an archival source in two admin tabs. Move it from one municipality to another in the first tab, let the transfer finish and save new alt text. In the older tab change only the title and save.

Error Lines:
- The save returned 303, cleared the new alt text and scheduled a move back to the previous municipality.

Evidence before the fix:
- `app/templates/admin/photo_edit.html:100-103` submits the previous selection even when the editor changed only the title.
- `app/admin/photo_edit.py:270-288,309-337` locks the latest draft and applies the submitted fields. Once the previous move finishes, the old selection is treated as a new transfer.

Known:
- A local integration check saved the initial form values, completed the private transfer with the real move job, saved new alt text and submitted the older values with a title edit. The owner changed back, the alt text was lost and one new move was queued. The test used temporary files and a rolled-back transaction.

Outcome:
- The editor submits the original municipality and a revision covering the photo, its editable fields, private permission details and document IDs. The save checks both against the locked draft before making changes.
- Missing or stale values return HTTP 409. The editor can copy unsaved text and open the latest draft to reapply it. The form offers no automatic merge or overwrite.
- The integration test reproduced the 303 after a completed transfer. It now checks that ordinary and multipart saves leave the new municipality, alt text, permission file, activity log and move queue intact. Same-municipality tests cover changes to metadata, permission notes and documents separately. A two-tab browser test covers recovery after an upload conflict.
