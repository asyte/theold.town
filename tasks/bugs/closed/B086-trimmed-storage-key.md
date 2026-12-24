B086: Storage key lookup misses occupied suffixes after trimming hyphens
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/211
Found: 2026-12-24, M1.023

Occurrences:
- 2026-12-24, M1.023. In PostgreSQL, create a municipality with a subdomain made of 50 letters, 11 hyphens and two more letters. Rename it so the original storage key stays occupied. Create a second municipality with the same 50 letters followed by `-2`. Ask for a free key for the original subdomain.

Error Lines:
- The lookup returned the occupied key ending in `-2` instead of the available key ending in `-3`.

Evidence before the fix:
- In `app/models/municipality.py`, `_pick_storage_key` trims trailing hyphens after shortening the base for a suffix. The prefix query in `free_storage_key` still requires those hyphens.

Outcome:
- The lookup trims trailing hyphens from its search prefix so it includes shortened keys. A PostgreSQL regression test checks that the occupied `-2` key is skipped.
- The [B078](B078-concurrent-municipality-create.md) retry also stops if the lookup ever returns the same conflicting key.
