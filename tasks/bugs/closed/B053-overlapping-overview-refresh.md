B053: Concurrent map refreshes can leave the overview pointing to a deleted archive
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/131
Found: 2026-12-19, M1.025

Occurrences:
- 2026-12-19, M1.025. Start with current overview B and previous overview A. Pause a rebuild of A after uploading its archive. Finish a refresh to C, then resume the first refresh.

Error Lines:
- Both refreshes completed successfully. The final manifest named A and the storage existence check for that archive returned false.

Evidence before the fix:
- `app/tiles/basemap.py:337-345` uploads a content-addressed archive before reading the current manifest.
- `app/tiles/basemap.py:348-365` writes the new manifest and removes the previous archive from the earlier snapshot.

Known:
- A controlled interleaving with temporary local storage and stub extraction reproduced the broken reference. Rebuilding the same contents reuses the old path. The other refresh deletes that path before the first refresh publishes it.

Outcome:
- The CLI and scheduled worker share a PostgreSQL transaction advisory lock from archive upload through manifest replacement and cleanup. Extraction and hashing can still overlap.
- The integration test reproduced the missing archive before the fix. It pauses either the rebuild after upload or the competing refresh before deletion, then checks both retained paths and the removal of the expired archive.
- Updated docs/commands.md and docs/ops/basemap.md to explain that overview publication requires the same PostgreSQL database for the CLI and workers.
