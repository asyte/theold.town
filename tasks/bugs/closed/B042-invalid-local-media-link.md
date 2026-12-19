B042: A malformed private media link can return a server error
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/80
Found: 2026-12-16, M1.012

Occurrences:
- 2026-12-16, M1.012. In the local storage route tests, use a future expiry with a non-ASCII character in the signature field of an invalid link.
- 2026-12-19, M1.012. Use a 5,000-digit expiry with a 64-character hexadecimal signature.

Error Lines:
- The local test client returned HTTP 500 for both requests. The route promises 404 for invalid links.

Evidence before the fix:
- `app/storage/local.py:217-221` passes the supplied string to `hmac.compare_digest`, which rejects non-ASCII strings with a type error. A long decimal expiry can also exceed Python's integer conversion limit and raise `ValueError`.
- `app/storage/web.py:84-92` expects invalid input to produce a false result and a 404.

Known:
- Reproduced locally with a synthetic link and no real file. This is an error-handling defect. The invalid link did not return any file contents.

Outcome:
- Local storage checks for 1 to 19 ASCII digits in the expiry and exactly 64 lowercase hexadecimal characters in the signature before converting the timestamp and comparing signatures.
- Route tests cover non-ASCII, short and non-hexadecimal signatures and oversized and non-numeric expiries. All return 404, as do expired and tampered links. A valid link still serves the private file.
