B065: A background admin request can consume a save confirmation before it is displayed
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/143
Found: 2026-12-19, M1.021

Occurrences:
- 2026-12-19, M1.021. Save a photo draft and pause before following the redirect. From the same session request place suggestions, then open the redirected photo page.

Error Lines:
- The flash was queued after the save. The JSON request returned 200 and cleared the flash. The photo page omitted the confirmation.

Evidence before the fix:
- `app/auth/sessions.py:195-202` clears pending messages on every authenticated GET and commits before the response type is known.
- `app/admin/places.py:31-42` returns JSON. `app/admin/photos.py:252-270` serves image streams. Neither renders the status region in `app/templates/admin/base.html:54-61`.

Known:
- A local test using the application routes and a rolled-back database transaction reproduced the missing confirmation. A second tab can make the background request during the redirect. The underlying save succeeds.

Outcome:
- Session lookup still refreshes idle time. The admin shell now clears messages only after a GET renders the status region in `admin/base.html`, before the response goes out. Refused form posts keep pending messages.
- The shell locks and rereads the session after rendering so it can keep messages appended during the request.
- The regression tests reproduced the missing confirmation with place suggestions, a private thumbnail and a sign-in redirect. Each now leaves the confirmation for the redirected draft page, and reloading that page shows no repeat. Shell tests also cover an HTML fragment, message order and a later save.
