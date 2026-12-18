B036: A long Windows metadata path leaves a file behind after a failed upload
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/74
Found: 2026-12-16, M1.012

Occurrences:
- 2026-12-16, M1.012. Use a temporary local storage root with an 88-character absolute path, a valid 63-character namespace and the ordinary `originals/{photo_uuid}/{asset_uuid}.webp` key. Call the storage backend’s `put`.

Error Lines:
- The 249-character object path was written. The 260-character metadata path failed with `[WinError 3]`, leaving the object without its metadata.

Evidence before the fix:
- `app/images/upload.py:80-89` uses a two-UUID original path.
- `app/storage/local.py:73-75,107-112` adds `.meta` and `.json`, then replaces the object before the metadata. `tests/integration/test_storage_contract.py` expects failed writes to leave no partial changes.

Known:
- Reproduced on the Windows development machine. A root one character shorter worked with the same key. This is a storage-level failure and a caller that performs extra cleanup may mask the leftover file.

Outcome:
- Windows local storage uses extended paths for both areas, keeping the same files, keys and URLs. With the reported 88-character root, creating, overwriting, reading and deleting the original now succeed on Windows.
- Local storage saves a copy of the previous JSON when present and replaces the JSON first. If that fails, the object is untouched. If replacing the object fails, the previous JSON is restored or the new record is removed.
- The storage tests cover the long original path and failures at either replacement for new and existing keys. Before the fix, a failed metadata replacement left new bytes behind in both cases. The tests now check the bytes, headers and temporary file cleanup.
