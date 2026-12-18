B035: Creating a municipality with subdomain nul fails on Windows
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/73
Found: 2026-12-16, M1.023

Occurrences:
- 2026-12-16, M1.023. With Windows local storage, use `nul` as a new municipality’s subdomain when that storage key is free. Try to initialize the namespace in a temporary storage root.

Error Lines:
- `FileNotFoundError: [WinError 3] The system cannot find the path specified` during namespace creation.

Evidence before the fix:
- `app/models/municipality.py:366-385` can return the subdomain itself as the storage key. `app/admin/municipalities.py:733-734` then ensures the namespace.
- `app/storage/keys.py:49-72` applies the device-name check to filenames but skips it for namespaces. `app/storage/local.py:78-88` creates those directories.

Known:
- On Windows, subdomain validation, key allocation and namespace validation all accepted `nul`. Initializing that namespace failed in a temporary directory while a normal town name worked.

Outcome:
- The public subdomain stays `nul`. New municipalities use `nul-2` for storage, then `nul-3` if the first choice is taken. The model and admin form use the same rule for all Windows device names on every platform.
- Existing keys and files are unchanged. Older namespaces named after devices remain usable on Linux and S3. Moving those namespaces to Windows local storage still requires a separate migration.
- The Windows admin creation test reproduced the HTTP 500 before the fix and now verifies the saved subdomain, storage key and all private and public folders. Tests also cover occupied suffixes, uppercase input and explicit keys.
