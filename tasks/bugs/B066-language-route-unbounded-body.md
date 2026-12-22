B066: The language route reads an unlimited request body on public sites
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/168
Found: 2026-12-21, M1.008

Occurrences:
- 2026-12-21, M1.008. Code review, then a local reproduction: a 100 MiB URL-encoded body posted to `POST /language` on the apex host, passed to the app in 1 MiB pieces.

Error Lines:
- The app read all 100 MiB before answering 303. Peak Python memory during the request was 200 MiB.

Evidence:
- `app/i18n/web.py:142-143` calls `await request.body()`, which buffers the whole body, and only then cuts it to `MAX_FORM_BYTES` (4 KiB, `app/i18n/web.py:35`).
- `app/i18n/web.py:114-118` serves the route, marked `PUBLIC`, on the apex, admin and municipality hosts.
- `app/auth/middleware.py:78-81` returns early on every host but the admin host, so its 1 MiB limit on form bodies (`app/auth/middleware.py:29`) does not cover the public hosts. uvicorn sets no body limit of its own.

Known:
- Anyone can send the request: on the public hosts it needs no session or token. Concurrent large posts each hold their whole body in memory.
- The admin host is not affected. The middleware refuses a form body over 1 MiB with 413, and other content types fail the CSRF check before the body is read.
- It is the only route that reads a request body on the public hosts.

Unknown:
- The body limit the production nginx configuration (M3.013) will set for the public hosts. A limit large enough for photo uploads (`max_image_bytes`, 512 MiB) would not protect this route if it applied to every host.

Next Steps:
- Read the body with `request.stream()` and stop after `MAX_FORM_BYTES`: answer 413, or ignore the rest. Test that an oversized body is not read past the limit, and that a normal switch still works on each host.
