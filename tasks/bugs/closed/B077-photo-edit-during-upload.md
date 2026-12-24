B077: Draft edits made while a permission document uploads disappear
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/194
Found: 2026-12-22, M1.032

Occurrences:
- 2026-12-22, M1.032. In Chromium, entered a title and attached a text file. Paused the outgoing save, edited the title again, then let the request complete.

Error Lines:
- The Save draft buttons were disabled, but the title remained editable. `Changed during upload` disappeared and the page reported “Draft saved.” with `Before save` back in the field.

Evidence before the fix:
- `app/static/js/photo-edit.js:51-67` disables only the submit buttons and takes a single FormData snapshot.
- `app/static/js/photo-edit.js:68-76` replaces the form on validation errors or navigates away on success without checking for edits made since submission.

Outcome:
- The editor captures the draft and attachments, then disables the controls until the next page or form loads. Saves without documents still use the native form.
- If the upload fails, the editor restores only the controls it disabled and keeps the values and files for retry.
- A Chromium test pauses the upload to check that all fields and save buttons are disabled. It interrupts the request, checks the original control states and saves a revised title with the same attachment.
