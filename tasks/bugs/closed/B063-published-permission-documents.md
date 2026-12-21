B063: Publishing removes the only admin links to a photo’s permission letters
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/141
Found: 2026-12-19, M1.032

Occurrences:
- 2026-12-19, M1.032. Attach a private permission document to a draft. Confirm the download link is present, then publish the photo and try to retrieve the letter from its admin page.

Error Lines:
- The published detail page contained no document link. The edit page returned 404. The same signed-in user could still download the letter with its saved URL (HTTP 200).

Evidence before the fix:
- `app/templates/admin/photo_edit.html:72-91` contains the private notes and document links. `app/templates/admin/photo_detail.html:18-23` exposes Edit only for drafts.
- `app/admin/photo_edit.py:59-71,126-129,144-168` restricts editing to drafts while permitting authorized downloads in other states.
- `app/models/photo.py:58-69` offers no transition back to draft after publication.

Known:
- The local integration check used a synthetic document, temporary storage and a rolled-back transaction. The file remained private and intact, but staff had no way to find its download link in the normal workflow.

Outcome:
- Once a photo leaves draft, its admin detail page shows the recorded basis, grantor, date, scope, private notes and document links in a read-only section. Drafts keep these details in the editor.
- An integration test follows a letter through publication, unpublishing and archiving. It checks the download contents and verifies that a representative of another municipality gets a 404 for both the page and the letter at each step.
