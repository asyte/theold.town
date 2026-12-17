B009: A failed queue send suppresses the next retry for up to an hour
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/47
Found: 2026-12-16, M1.011

Occurrences:
- 2026-12-16, M1.011. Simulate a successful deduplication claim followed by a broker publish failure. Restore publishing and immediately enqueue the same task with the same key.

Error Lines:
- Two enqueue calls produced one failed send, zero releases and a claim with a 3,600-second expiry.

Evidence before the fix:
- `app/jobs/enqueue.py` claimed the key before `apply_async` and left it set on failure.
- `app/jobs/runner.py` cleared the key when a worker started. `app/images/jobs.py` uses these keys for periodic recovery.

Known:
- Reproduced with a mock task and in-memory claim tracking. When the first send never reaches the broker, no worker can clear the key. Subsequent reconciliation passes can skip needed image work, including removals.

Unknown:
- Whether a particular failed send reached the broker before the caller received an error.

Outcome:
- Each send stores a unique token in Redis and passes it to the worker. If publishing fails, the sender releases its claim and re-raises the original error. A healthy retry can queue immediately.
- The sender and worker both compare the token and delete the key in one Redis operation. A late failure or delivery cannot clear a newer claim. If Redis is unavailable during cleanup, the existing expiry still applies.
- Redis tests cover immediate retry, duplicate suppression, a replacement claim during a failed send, late delivery and messages queued before tokens were added. A real Celery worker also verifies that starting a job clears its claim.
