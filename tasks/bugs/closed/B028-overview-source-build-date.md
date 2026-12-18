B028: Overview refresh reports an older local basemap as today’s build
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/66
Found: 2026-12-16, M1.025

Occurrences:
- 2026-12-16, M1.025. Refresh the overview in temporary storage with `theoldtown basemap overview --source path/to/20251215.pmtiles` using a dated copy of the test fixture.

Error Lines:
- The CLI and overview manifest both reported `2026-12-16` as the source build date.

Evidence before the fix:
- `app/cli.py:326-342` passes a custom source without a build date and prints the resulting build date.
- `app/tiles/basemap.py:298-316` only discovers the date for automatic downloads. Otherwise it substitutes today’s UTC date, even though `made_at` already records the refresh time.

Known:
- Reproduced using a local archive. Processing an older file does not establish that its source was built on the day of processing. The recorded provenance can mislead operators checking map freshness.

Outcome:
- A custom file or URL supplies the source date only when its filename is a valid `YYYYMMDD.pmtiles` and no explicit date was supplied. Automatic downloads keep the date of the selected build.
- The manifest records an unknown `build_day` as `null`. The command, log and dashboard report an unknown date. The UTC refresh time stays in `made_at`.
- Regression tests reproduced the incorrect refresh date with dated, undated and invalidly dated archives. They check the CLI and manifest, URL handling and the dashboard caption.
- Updated the `theoldtown basemap overview --source` entry in `docs/commands.md` and the refresh instructions in `docs/ops/basemap.md`.
