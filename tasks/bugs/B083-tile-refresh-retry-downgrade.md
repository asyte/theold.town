B083: Retrying a failed refresh can replace active municipality tiles with an older build
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/180
Found: 2026-12-22, M1.027

Occurrences:
- 2026-12-22, M1.027. In PostgreSQL, started with ready tiles dated 2026-12-16 due for a scheduled refresh. Configured a missing local 20261215.pmtiles, then restored that file from a fixture and retried without changing the area. A stand-in copied the fixture for the extraction step.

Error Lines:
- The failed attempt kept the 2026-12-16 path. The retry reported `ready`, changed the path and set the build date to 2026-12-15.

Evidence:
- `app/tiles/municipality.py:95-119` admits failed jobs but carries the previous build date forward only for a ready municipality.
- `app/tiles/municipality.py:178-194` marks the first attempt failed. The next attempt then skips the date comparison because `previous_build` is absent.
- `app/tiles/municipality.py:166-175` switches the active map and schedules the newer archive for retirement.

Known:
- A periodic refresh is supposed to look for a newer build. With unchanged areas, the same older source is correctly skipped on an uninterrupted refresh. Area edits can legitimately require regeneration using the same source.

Unknown:
- Whether an explicit operator override should ever allow an older source for unchanged areas.

Next Steps:
- Preserve the distinction between a failed periodic refresh and a failed area rebuild across retries and worker restarts. Test an older, equal and newer source after failure, plus an actual area edit.
