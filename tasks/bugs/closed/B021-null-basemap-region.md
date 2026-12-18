B021: An empty region can trigger an unrestricted basemap extraction
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/59
Found: 2026-12-16, M1.025

Occurrences:
- 2026-12-16, M1.025. Create a disposable `area.geojson` containing the JSON value `null`. Use only the local fixture with `theoldtown basemap extract out.pmtiles --region area.geojson --source tests/data/basemap-pontiac.pmtiles`.

Error Lines:
- The command returned exit code 0 and a 706,120-byte archive identical to an extraction without a geographic limit.

Evidence before the fix:
- `app/cli.py:371-382` checks whether the region path was supplied, then parses its contents and accepts `None`.
- `app/tiles/basemap.py:172-186` sends neither a bounding box nor a region in that case.

Known:
- Reproduced locally. A missing geographic constraint is valid for the overview helper, but the area extraction CLI promises a bounded operation. With the default source and zoom this would ask for worldwide coverage. No remote extraction was attempted.

Outcome:
- `theoldtown basemap extract` validates `--region` before looking up a build or extracting tiles. It accepts a GeoJSON Polygon or MultiPolygon, either directly or in a Feature, with closed rings of nonzero area. The overview command can still extract the whole world.
- Repeating the local reproduction now gives exit code 1, an error naming `--region` and no output archive. Regression tests verify that invalid regions reach neither source lookup nor extraction.
- Updated the basemap extract row in `docs/commands.md` with the accepted region formats and when validation runs.
