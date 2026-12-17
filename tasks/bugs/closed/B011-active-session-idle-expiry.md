B011: A one-minute idle timeout signs out active editors
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/49
Found: 2026-12-16, M1.014

Occurrences:
- 2026-12-16, M1.014. Set `SESSION_IDLE_MINUTES=1`, start a session and make authenticated requests 30, 59 and 61 seconds after sign-in.

Error Lines:
- The first two requests succeed. The third deletes the session after only two seconds of inactivity.

Evidence before the fix:
- `app/config.py:69-72` accepts any positive minute count.
- `app/auth/sessions.py:50,78-82,185-196` checks expiry before it considers updating `last_seen_at`, with both intervals equal to one minute.

Known:
- A controlled-clock check confirmed that neither successful request updated the timestamp. With this setting every session expired after a minute regardless of activity.

Outcome:
- With `SESSION_IDLE_MINUTES=1`, each valid authenticated request updates `last_seen_at`. Longer timeouts keep the existing limit of one update per minute. Activity never moves the absolute expiry.
- PostgreSQL tests use a controlled clock to check requests at 30, 59, 61 and 120 seconds, rejection after a full idle minute, expiry at the absolute deadline and the default write limit.
