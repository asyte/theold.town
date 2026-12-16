B005: A failed basemap extraction deletes an existing output file
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/43
Found: 2026-12-16, M1.025

Occurrences:
- 2026-12-16, M1.025. In a temporary directory, copy the Pontiac fixture to `existing.pmtiles`. Call `extract` with a missing local source, that destination, bounds `-88.64,40.87,-88.62,40.89` and max zoom 5.

Error Lines:
- `BasemapError: pmtiles extract failed` was followed by the loss of the 706,120-byte destination.

Evidence before the fix:
- `app/cli.py:354-382` passed the output path from `theoldtown basemap extract` straight to the extractor.
- `app/tiles/basemap.py:176-190` wrote directly to the destination and removed it on a nonzero exit.

Known:
- Reproduced with the installed pmtiles program and a disposable copy of `tests/data/basemap-pontiac.pmtiles` on Windows. An unsuccessful export should preserve the last good file.
- Simulating a timeout or an invalid archive after a partial write left the partial bytes in place of the original.

Outcome:
- `extract` writes to a temporary directory under the destination's parent, verifies the archive and replaces the destination atomically. The `theoldtown basemap extract` row in `docs/commands.md` documents when replacement happens.
- Regression tests compare the original bytes after a missing source, a timeout and failed verification. They also check successful replacement and cleanup. All 43 basemap tests passed on Windows.
- The Windows CLI preserved the 706,120-byte fixture with a missing source and with a locked destination. Once unlocked, the replacement passed `pmtiles verify`.
