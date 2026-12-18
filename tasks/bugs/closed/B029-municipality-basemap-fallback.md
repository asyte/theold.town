B029: The documented local basemap fallback cannot be used by municipality jobs
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/67
Found: 2026-12-16, M1.027

Occurrences:
- 2026-12-16, M1.027. Follow the local-file fallback under “If the builds disappear” in the basemap guide. After selecting a local archive for the overview, try to point the municipality generation job at that same file.

Error Lines:
- The job accepts only a municipality ID and always attempts remote build discovery. There is no input for the local archive described in step 3.

Evidence before the fix:
- `docs/ops/basemap.md:48-54` instructs operators to use a downloaded PMTiles file for both workflows.
- `app/tiles/jobs.py:30-33` and `app/tiles/municipality.py:184-185` always call `latest_build`, which uses dated HTTP requests in `app/tiles/basemap.py:95-105`.

Known:
- The CLI can read a local file for the overview and manual extracts. Following the documented procedure cannot restore municipality tile generation during an upstream outage.

Outcome:
- Set `BASEMAP_LOCAL_FILE` to the absolute path of a dated `YYYYMMDD.pmtiles` archive and restart workers. Municipality generation, overview refresh and manual extracts use that file without online discovery. An explicit CLI `--source` still takes precedence.
- The worker records the filename's build date even outside the online search window. A missing archive fails the job and it can be retried once the file is available.
- Regression tests cover the worker retry with a real PMTiles extract, invalid paths and dates, command defaults and explicit overrides.
- Updated the basemap commands, download and retry instructions in [Commands](../../../docs/commands.md#maps) and the [recovery guide](../../../docs/ops/basemap.md#if-the-builds-disappear).
