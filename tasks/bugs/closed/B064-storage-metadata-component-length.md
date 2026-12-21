B064: Valid storage names can exceed the local metadata filename limit
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/142
Found: 2026-12-19, M1.012

Occurrences:
- 2026-12-19, M1.012. Use a temporary local store on Windows. Write a public object under `demo/web/` with a final component of 250 letters, then repeat with 251 and 255 letters.

Error Lines:
- The 250-character name succeeded. The two longer names failed with `WinError 123` while building or writing the metadata path.

Evidence before the fix:
- `app/storage/keys.py:46-49,95-108` permits each name to contain up to 255 characters within a 512-character key.
- `app/storage/local.py:85-87,102-104` appends `.json` to the final component, resulting in 256 to 260 characters for valid object names.

Known:
- Native Windows storage calls reproduced the failure with short parent paths. Extended paths from B036 address overall path length. This limit affects an individual component. Current generated image names are shorter.

Outcome:
- Local storage keeps `.meta/{key}.json` for final names of up to 250 characters. For 251 through 255 characters it writes the same JSON at `.meta/.long/{key}`. No namespace can start with a dot, so the two layouts stay separate. Object paths, URLs and S3 keys are unchanged.
- On filesystems with a 255-character limit, no existing metadata needs moving. A store that previously supported longer filenames would need to move any such JSON records to the new path.
- The regression test reproduced WinError 123 at 251 characters on Windows. It now writes 250-, 251- and 255-character names together, reads their bytes and headers, then checks that deletion removes the objects and metadata.
