B006: A photo’s own colorized web copy can replace its original
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/44
Found: 2026-12-16, M1.036

Occurrences:
- 2026-12-16, M1.036. Add a colorization, review it, publish the photo and generate its web copies. In Replace image for the original, choose the unchanged full-width public WebP of the colorization.

Error Lines:
- The replacement reaches `db.delete(old)` instead of showing “A restored or colorized image cannot replace the original.”

Evidence before the fix:
- `app/admin/photos.py:353-390` compared the upload digest only with the source and private WebP digests of current altered versions.
- `app/images/__init__.py:98-104` re-encodes web copies. `app/images/jobs.py:110-116` derived their filenames from the resulting digests.

Known:
- An isolated test used a synthetic 1024 × 640 image, the real image encoders and the replacement function with a stub database. The source and private WebP were rejected. The generated WebP was accepted as the original. This breaks the M1.036 rule protecting originals.
- The admin upload route returned 303 and queued replacement jobs for both a colorization and a restoration in the regression test.

Outcome:
- Before writing public files, the worker records their SHA-256 checksums on the restored or colorized version. The replacement check uses them for as long as that version exists, including after unpublishing or regenerating its web copies.
- Migration `224a937b70b6` recovers the 24 hexadecimal digits of each digest available in existing filenames, including files pending cleanup. It cannot recover copies whose paths were already removed from both inventories.
- Regression tests cover full-width and smaller WebPs, square thumbnails, JPEG previews and a saved copy after unpublishing. Each attempt returns 422 and leaves the original file, reviewer and review time intact.
