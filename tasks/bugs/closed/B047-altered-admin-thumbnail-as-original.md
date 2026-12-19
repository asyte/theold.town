B047: A private thumbnail of an altered version can replace the original
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/125
Found: 2026-12-19, M1.036

Occurrences:
- 2026-12-19, M1.036. On a draft with a colorization, save the thumbnail shown on the admin detail page. Select the unchanged WebP when replacing the original.

Error Lines:
- The replacement check accepted the altered image and reached `db.delete(old)` for the original.

Evidence before the fix:
- `app/templates/admin/photo_detail.html:65` and `app/admin/photos.py:262-270` serve the private thumbnail for a version.
- `app/images/__init__.py:76-77` creates a separate thumbnail. `app/images/upload.py:98-99` saves it without recording its checksum.
- `app/models/photo.py:282-287` and `app/admin/photos.py:370-390,475-476` compare the other copies before retiring the original.

Known:
- A synthetic 1024 × 640 image produced a 320 × 200 private thumbnail. A check with all public checksums present reproduced the deletion decision. A second check downloaded the thumbnail from the admin route and submitted it as an original in a rolled-back integration test. The route returned 303 and the old original row was gone. B006 covered the public square thumbnail.

Outcome:
- Uploads record SHA-256 checksums while streaming both private WebPs to storage. The original replacement check compares the upload with each current restoration and colorization before clearing any reviews.
- Migration `8f0a0c172b86` hashes existing private thumbnails, including those still in a draft’s previous municipality. Updated docs/commands.md and migrations/README.md to describe the storage reads during `alembic upgrade head`. If a checksum is missing, replacement checks the file again. A saved copy cannot be identified from a thumbnail that remains missing.
- The regression tests reproduced 303 responses for both kinds of altered version. Uploading either admin thumbnail now returns 422 and preserves the original file, reviewer, review time, storage usage and job queue.
