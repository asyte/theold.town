B038: A failed map dependency download removes the installed assets
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/76
Found: 2026-12-16, M1.025

Occurrences:
- 2026-12-16, M1.025. Use a temporary vendor folder with a dummy existing version. Simulate a download or checksum error in each of the MapLibre, PMTiles and Terra Draw update functions.

Error Lines:
- All three functions removed the previous package directory before the simulated download failure.

Evidence before the fix:
- `scripts/mapvendor.py:182-198,220-233` removes the installed folders before fetching and verifying replacements.
- `app/templating.py` resolves static asset paths when rendering templates. Missing assets can break map pages until restored.

Known:
- Reproduced in disposable folders with a simulated checksum mismatch. A failed refresh should leave a working set of assets in place. The checked-in asset directories were untouched during verification.

Outcome:
- `python scripts/vendor-map-assets.py` stages all packages, fonts, sprites, licenses and the generated style before replacing any installed files. Updated the command description in `docs/commands.md`.
- An installation error reverses completed renames. If a file stays locked and prevents recovery, the script reports where it kept the remaining backups.
- Offline tests cover interrupted downloads, checksum and Node failures, rollback, and a successful update that preserves unrelated files. A refresh with the pinned downloads in a temporary copy reproduced all 786 checked-in files byte for byte.
