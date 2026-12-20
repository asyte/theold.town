B054: Malformed outline service responses interrupt municipality creation
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/132
Found: 2026-12-19, M1.037

Occurrences:
- 2026-12-19, M1.037. Use an HTTP test transport to return a numeric `features` field from TIGERweb or a Nominatim feature with a string for `properties`.

Error Lines:
- TIGERweb raised `TypeError: 'int' object is not iterable`. The Nominatim lookup raised `AttributeError: 'str' object has no attribute 'get'`.

Evidence before the fix:
- `app/places/outlines.py:122-129,219-226` assumes iterable features and object properties. `_found` calls `.get` at line 134.
- `app/places/outlines.py:246-253` and `app/admin/municipalities.py:616-625` handle `LookupFailed` for fallback or a recoverable message.

Known:
- Both simulated upstream responses had HTTP status 200 and valid JSON. The exceptions escape the existing fallback paths. No external service was contacted.

Unknown:
- Whether either provider has returned these shapes during a real service incident.

Outcome:
- TIGERweb and Nominatim outline lookups now require a list of feature objects. Nominatim also needs an object for each place's properties. Malformed responses raise `LookupFailed`. An empty list still means no match.
- Tests reproduced both exceptions with mocked HTTP 200 responses. They verify that a malformed Census response triggers one Nominatim search and that malformed OpenStreetMap properties return the search form with a retry message and HTTP 502.
