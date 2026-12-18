B027: A single US outline lookup can exceed the configured service’s request rate
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/65
Found: 2026-12-16, M1.037

Occurrences:
- 2026-12-16, M1.037. Use a mock HTTP transport where TIGERweb has no outline and the Nominatim search returns one match. Record the start times for the search and lookup calls made by `place_outline`.

Error Lines:
- The two Nominatim calls started less than one second apart, with a measured gap of 0.0 seconds to one decimal place.

Evidence before the fix:
- `docs/ops/places.md` specifies at most one request per second for the default Nominatim service.
- `app/places/outlines.py:243-245` follows a successful search immediately with a lookup. `_get_json` has no pacing.

Known:
- Reproduced without querying a live service. A single editor action can issue both calls back to back, even with autocomplete disabled. The service may refuse the second call and leave the editor without an outline.

Unknown:
- Whether any live requests have already been throttled.

Outcome:
- The US fallback requests the best match and its simplified polygon in one Nominatim search. A missing polygon or a point leaves the manual drawing option available without a second request.
- An immediate mock response reproduced the extra lookup before the fix. Regression tests count requests for both empty and failed TIGERweb responses, so the check is independent of timing.
- Updated `docs/ops/places.md`. The separate search and selection steps outside the US are unchanged.
