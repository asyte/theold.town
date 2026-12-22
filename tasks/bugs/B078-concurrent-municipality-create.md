B078: Two simultaneous municipality submissions can return a server error
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/177
Found: 2026-12-22, M1.023

Occurrences:
- 2026-12-22, M1.023. Submitted the same valid manual municipality form twice in Chromium against the test database. Used a barrier after the storage key lookup so both requests finished checking availability before either inserted.

Error Lines:
- One request redirected to the saved municipality and the other returned HTTP 500. A third, sequential submission returned HTTP 400 with the expected duplicate subdomain message.

Evidence:
- `app/admin/municipalities.py:301-306` checks availability before the insert.
- `app/models/municipality.py:293,319,377-389` makes subdomain and storage key unique and chooses a key by querying current rows.
- `app/admin/municipalities.py:750-759` flushes the insert without handling a uniqueness conflict from a concurrent submission.

Known:
- The database preserves uniqueness. The losing submission gets a generic error instead of the normal form feedback. The barrier only controlled timing.

Unknown:
- How often two submissions overlap in practice.

Next Steps:
- Handle the relevant uniqueness conflicts on flush, roll back and redisplay the submitted form with the duplicate message. Retry key selection if only the storage key collided. Test with two independent transactions.
