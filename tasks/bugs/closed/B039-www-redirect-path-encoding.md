B039: The www redirect changes paths containing encoded delimiters
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/77
Found: 2026-12-16, M1.006

Occurrences:
- 2026-12-16, M1.006. Request `http://www.localhost/year%231910?q=town` with redirects disabled. Repeat with `/a%3Fb%2Fc?x=1`.

Error Lines:
- The first Location was `http://localhost/year#1910?q=town`. The second ended with `/a?b/c?x=1`.

Evidence before the fix:
- `app/hosts.py:210-217` constructs the destination using the decoded ASGI path and appends the original query.
- M1.006 specifies that the apex redirect preserves the path and query.

Known:
- Reproduced in the local test client. Encoded characters become URL delimiters, moving path content into a fragment or query and changing the location the browser requests.

Outcome:
- The 301 redirect from `www` uses the encoded ASGI path and keeps the query string intact. If the server omits `raw_path`, the redirect quotes the decoded path. In that case an escaped slash is already indistinguishable from a path separator.
- Routing tests check the exact `Location` for escaped hashes, question marks, slashes and percent signs with a query string. They also cover a deployment prefix and the fallback without `raw_path`.
