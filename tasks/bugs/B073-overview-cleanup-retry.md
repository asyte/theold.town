B073: An expired overview map stays in storage after a failed deletion
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/175
Found: 2026-12-22, M1.025

Occurrences:
- 2026-12-22, M1.025. Refreshed the overview with four distinct archives A through D in temporary local storage. Simulated one busy file when publishing C, retried C, then published D.

Error Lines:
- After D, the storage checks for A, B, C and D returned `[True, False, True, True]`. Deletion of A was attempted only once.

Evidence:
- `app/tiles/basemap.py:356-374` writes the manifest for C with B as its previous archive before trying to remove A.
- `app/tiles/basemap.py:375-378` takes the deletion target only from the old manifest. Retrying C now reads C and B. Neither mentions A.
- `docs/ops/basemap.md` says the replaced overview is deleted after the next refresh.

Known:
- The current map remains usable. A single temporary file lock can leave a full archive consuming space indefinitely. The check used stand-in archive bytes and a single publisher.

Unknown:
- How many unreferenced archives exist in deployed storage, if any.

Next Steps:
- Keep failed deletions in a durable queue and recheck the current and previous paths under the publication lock before deleting. Test both retrying C and reusing A as a later map.
