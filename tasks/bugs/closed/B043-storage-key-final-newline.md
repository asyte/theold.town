B043: Storage key validation accepts a trailing newline
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/81
Found: 2026-12-16, M1.012

Occurrences:
- 2026-12-16, M1.012. Call `parse_key` with a newline at the end of either an otherwise valid namespace or the final filename.

Error Lines:
- Both `demo\n/web/ok` and `demo/web/bad\n` were accepted with the line-feed character intact.

Evidence before the fix:
- `app/storage/keys.py` used `match` with a final `$` anchor for both fields.
- The storage key contract in the same module limits names to the documented portable character set before touching either backend.

Known:
- Verified directly against the key parser. In Python the final anchor can match immediately before a trailing newline. This accepts a name outside the portable storage contract.

Unknown:
- Whether any non-generated keys already contain trailing line breaks.

Outcome:
- The parser uses `fullmatch` for the namespace and every name in the path. A trailing newline raises `InvalidKeyError`.
- Parser tests cover a newline at the end of the namespace, an intermediate name and the filename. Storage tests confirm that invalid namespaces and filenames never reach the read or write methods of either backend.
