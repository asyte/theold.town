B049: A failed private file deletion leaves retired images and permission documents behind
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/127
Found: 2026-12-19, M1.032

Occurrences:
- 2026-12-19, M1.032. On Windows, keep a private image or permission document download open. Replace the image or remove the document in another tab. Close the download after the save.

Error Lines:
- Deletion raised `PermissionError` with `WinError 32`. Both open files remained on disk after the streams closed.

Evidence before the fix:
- `app/admin/photo_edit.py:249-254,349-361` commits document changes before attempting removal and only logs errors.
- `app/admin/photos.py:470-476`, `app/admin/photo_versions.py:139-142` and `app/images/upload.py:45-51` follow the same pattern for old private image files.
- `app/storage/local.py:184` unlinks the file. `app/images/jobs.py` reconciles public copies and active moves.

Known:
- A native Windows check used temporary local storage with synthetic files and held the read streams open after one chunk. The unopened thumbnail was removed. The retired private files had no pending cleanup record. No public exposure was observed.

Unknown:
- How many retired private files remain in existing installations after past deletion failures.

Outcome:
- Migration `81e2a2efcf13` adds `private_file_removal`. Replacing an image, deleting a version or removing a permission document records each retired storage key in the same transaction as the edit. A pending move can leave a document in both municipality folders, so the edit records both keys.
- The app tries each deletion after commit. The existing five-minute reconciliation job retries outstanding keys and clears each one once storage confirms deletion or absence. Updated the recovery command in `docs/commands.md`.
- Integration tests cover an open Windows download, transient storage failures, a missing file, a move, a rolled-back edit and interrupted cleanup. The migration cannot identify files left behind before this fix.
