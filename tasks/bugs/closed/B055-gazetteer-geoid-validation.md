B055: Imported Census places can appear in search but fail when selected
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/133
Found: 2026-12-19, M1.037

Occurrences:
- 2026-12-19, M1.037. In a temporary copy of the Gazetteer fixture, change the Colorado place code `0811810` to `811810` by dropping the initial zero. Parse the three data files together.

Error Lines:
- The parser returned all 12 rows, including the six-digit code. Selecting this result reaches the 404 branch for an invalid place.

Evidence before the fix:
- `app/places/gazetteer.py:170-177,216,272-285` accepts a nonempty GEOID without checking the format for the source file.
- `app/admin/municipalities.py:577,608,634-636` builds a link for the row but requires a valid code on selection. `app/places/outlines.py:49,75-76` accepts seven or ten digits.

Known:
- The malformed row passes parsing and fits the database column. The parser check used fixture copies and did not replace a live place list. B026 covered missing datasets.

Unknown:
- How often locally supplied files lose leading zeros during processing.

Outcome:
- `theoldtown places import` checks each GEOID before replacing the list. Places require 7 ASCII digits, county subdivisions 10 and counties 5. Invalid codes stop the import with the file, line number and expected format.
- Tests cover short and long codes, letters and non-ASCII digits in all three files. A PostgreSQL CLI test drops the leading zero from `0811810` and verifies that the rejected refresh leaves all 12 rows and the original Cañon City search result intact.
- Updated `docs/commands.md` and `docs/ops/places.md` with the import checks and guidance on leading zeros.
