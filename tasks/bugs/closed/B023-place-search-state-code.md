B023: Searching for Pontiac, MI also returns places in Missouri
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/61
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. Load the repository’s Gazetteer fixtures and search for `Pontiac, MI`. Compare the results with `Pontiac, Mich`.

Error Lines:
- The state filter for `MI` includes `MI`, `MN`, `MS` and `MO`, so Pontiac, Missouri is also eligible.

Evidence before the fix:
- `app/places/search.py:29-39,71-75` combines exact postal codes with every state name beginning with those letters.
- `tests/integration/test_place_lookup.py:133-157` includes both Pontiac locations but tests `IL` and `mich` as filters.

Known:
- The helper returned four states for the exact postal abbreviation. The search documentation explicitly uses `MI` as a state code. An editor can select the wrong place and outline.

Outcome:
- An exact postal code takes precedence over a state name prefix, regardless of case. This fixes ambiguous matches for `AL`, `AR`, `CO`, `MA`, `MI`, `MO` and `NE`.
- The Gazetteer regression test checks that `Pontiac, MI`, `Pontiac, mi` and `Pontiac, Mich` return only Michigan. The shorter prefix `Pontiac, M` still finds both Michigan and Missouri.
