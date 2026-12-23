B077: Draft edits made while a permission document uploads disappear
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/194
Found: 2026-12-22, M1.032

Occurrences:
- 2026-12-22, M1.032. In Chromium, entered a title and attached a text file. Paused the outgoing save, edited the title again, then let the request complete.

Error Lines:
- The Save draft buttons were disabled, but the title remained editable. `Changed during upload` disappeared and the page reported “Draft saved.” with `Before save` back in the field.

Evidence:
- `app/static/js/photo-edit.js:51-67` disables only the submit buttons and takes a single FormData snapshot.
- `app/static/js/photo-edit.js:68-76` replaces the form on validation errors or navigates away on success without checking for edits made since submission.

Known:
- This occurs in a single tab with one save. The document upload path keeps the live form open throughout the request. The server receives only the first title.

Unknown:
- Whether the editor should allow continued typing during a long save.

Next Steps:
- Take the form snapshot before disabling all editable controls, restore their former states on failure, or preserve later edits explicitly. Delay a multipart save in a browser test and verify that no accepted input disappears.
