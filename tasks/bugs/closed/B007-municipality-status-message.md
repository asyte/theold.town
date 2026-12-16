B007: Municipality status changes lose the confirmation message
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/45
Found: 2026-12-16, M1.028

Occurrences:
- 2026-12-16, M1.028. Publish, unpublish, archive or restore a municipality with normal per-request database sessions. Follow the redirect to the edit page.

Error Lines:
- The status changes successfully, but the page has no success message.

Evidence before the fix:
- `app/admin/municipalities.py:905-909` committed the change before calling `flash`.
- `app/admin/shell.py:124-131` assigns the message to the session row. `app/db.py:147-156` closes the database session without another commit.
- `tests/integration/test_municipalities.py:75-78` shared one ORM session across requests, keeping unsaved changes visible.

Known:
- The redirect starts a new request. The session row needs to contain the message before the first request closes. The create and edit paths save it before committing.

Outcome:
- The status handler saves the confirmation, municipality change and activity entry in one transaction.
- The municipality test clients now open a database session for each request. This reproduced the missing publish and archive messages before the fix.
- The tests check that publishing, unpublishing, archiving and unarchiving each show one confirmation on the redirected edit page and none on refresh.
