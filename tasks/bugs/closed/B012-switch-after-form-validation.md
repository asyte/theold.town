B012: Switching municipalities after a profile error opens a 405 page
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/50
Found: 2026-12-16, M1.021

Occurrences:
- 2026-12-16, M1.021. With two municipalities available, submit an account profile with a whitespace-only display name. On the validation page, choose another municipality and press Switch.
- 2026-12-16, M1.034. Try to publish an incomplete draft. On the page listing missing requirements, switch municipalities.

Error Lines:
- `POST /municipality` returns 303, followed by `GET /account/profile` returning 405 Method Not Allowed.

Evidence before the fix:
- `app/templates/admin/base.html:48` copies the current URL into the switcher’s `next` field.
- `app/admin/shell.py:108-121` redirects there after saving. `app/admin/account.py:175-208` renders errors at the POST-only profile path.
- `app/admin/photo_publication.py:179-186,204-208` also renders the switcher on a POST-only path. The rendered form targets `/photos/{id}/publish` for the return GET, which the route rejects.

Known:
- Reproduced with the signed-in request state and a stub database. The selection is saved, but the redirected request cannot open the account page.

Outcome:
- PostgreSQL integration tests reproduced the 405 after profile and password errors and after failed attempts to publish a photo or municipality.
- The municipality and language switchers now return to account settings, the photo detail page or the municipality edit page after those errors. On GET pages they keep the current path and query string.
- Tests submit the rendered municipality switcher, follow the 303 and verify that the expected page opens with the new municipality selected.
