B078: Two simultaneous municipality submissions can return a server error
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/177
Found: 2026-12-22, M1.023

Occurrences:
- 2026-12-22, M1.023. Submitted the same valid manual municipality form twice in Chromium against the test database. Used a barrier after the storage key lookup so both requests finished checking availability before either inserted.

Error Lines:
- One request redirected to the saved municipality and the other returned HTTP 500. A third, sequential submission returned HTTP 400 with the expected duplicate subdomain message.

Evidence before the fix:
- `app/admin/municipalities.py:301-306` checks availability before the insert.
- `app/models/municipality.py:293,319,377-389` makes subdomain and storage key unique and chooses a key by querying current rows.
- `app/admin/municipalities.py:750-759` flushes the insert without handling a uniqueness conflict from a concurrent submission.

Outcome:
- Creation uses a savepoint for the insert. If another transaction takes the subdomain, the form keeps the submitted values and shows the usual duplicate message with HTTP 400.
- PostgreSQL can report the storage key first when both values collide. Creation checks the subdomain again before choosing another key. Only a successful insert ends a redirect, creates folders, records activity or queues tiles.
- PostgreSQL tests commit a competing create or rename on a separate connection between key selection and insertion. They cover collisions on both values, the subdomain alone and the storage key alone. [B086](B086-trimmed-storage-key.md) covers a shortened key that could prevent a retry from making progress.
