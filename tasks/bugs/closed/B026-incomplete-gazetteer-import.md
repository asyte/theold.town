B026: A truncated Gazetteer refresh can replace a complete place list
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/64
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. Copy `tests/data/gazetteer` and keep only the header in the subdivisions file. Run `gazetteer.parse` on the copy. Repeat with only the counties file reduced to its header.

Error Lines:
- The parser accepted 8 rows instead of 12 without subdivisions. Without counties it accepted all 12 with the four subdivision county labels blank.

Evidence before the fix:
- `app/places/gazetteer.py:141-152,175-177,212-248` checks only that the places file yields places. Missing county codes fall back to empty strings.
- `app/places/gazetteer.py:251-263` deletes the old list and inserts the parsed rows. `app/cli.py:433-440` commits the replacement.

Known:
- Reproduced on temporary fixture copies without replacing any database rows. The import can complete successfully after losing towns or disambiguating labels. Missing required columns can also raise a raw `KeyError`.

Outcome:
- `theoldtown places import` checks the required columns, GEOIDs and names before loading the database. All three files must yield usable rows, and each retained subdivision must have a matching county name.
- A failed check reports the input problem and leaves the previous list intact. Regression tests cover header-only refreshes against PostgreSQL, missing columns, unusable rows, missing county names and truncated UTF-8.
- Updated `docs/commands.md` and `docs/ops/places.md`. These checks do not assume fixed national totals. A file truncated between valid rows may still pass.
