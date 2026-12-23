B067: Numbers over 4,300 digits in a Host port or preview token cause a 500
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/169
Found: 2026-12-21, M1.006

Occurrences:
- 2026-12-21, M1.006. `GET /healthz` with `Host: theold.town:` followed by 4,301 digits.
- 2026-12-21, M1.024. `GET /` on a draft municipality's host with `?preview=` followed by 4,301 digits, a dot and any signature.

Error Lines:
- `ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has 4301 digits; use sys.set_int_max_str_digits() to increase the limit`
- Both requests were answered 500 and logged by `app.error` as "Unhandled exception". With 4,300 digits the same requests get 400 ("invalid Host header") and 404.

Evidence before the fix:
- `app/hosts.py:152-155` checks that the port is ASCII digits, then calls `int(port_text)`. Python 3.12 refuses to convert more than 4,300 digits and raises `ValueError`, but `HostMiddleware` catches only `MalformedHostError` (`app/hosts.py:199-203`).
- `app/hosts.py:389-392` does the same with a preview token's expiry. `resolve_municipality` calls it on every request to a draft municipality's site (`app/hosts.py:439-442`).

Known:
- Reproduced in unit tests through the app's full middleware stack, with the database lookup replaced by a draft municipality.
- On a draft's host the 500 differs from the 404 for an unknown subdomain, so it tells anyone that a draft exists there. Drafts are otherwise hidden from the public.
- `app/storage/local.py` already bounds the digits of signed URL expiries (`[0-9]{1,19}`).

Outcome:
- `parse_host` accepts one to five ASCII digits before converting the port and checking the range 1–65535. `check_preview_token` accepts one to nineteen ASCII digits for the expiry, matching signed storage URLs. Leading zeros count toward both limits.
- The middleware tests reproduced both 500 responses before the fix. With 4,301 digits the host now gets 400 and the draft returns the usual 404 page. Boundary tests cover port 65535, a 19-digit expiry and both limits exceeded by one digit.
