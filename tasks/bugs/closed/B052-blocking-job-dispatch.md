B052: Slow job submission blocks unrelated requests on the API event loop
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/130
Found: 2026-12-19, M1.011

Occurrences:
- 2026-12-19, M1.011. Queue three jobs on an asynchronous SQLAlchemy session. Give each test task a synchronous 150 ms send delay and measure a separate coroutine scheduled every 10 ms during commit.

Error Lines:
- The commit took about 453 ms. The unrelated coroutine also stopped running for about 453 ms.

Evidence before the fix:
- `app/jobs/enqueue.py:64-92,100-115` runs each broker call and Celery submission synchronously in the commit hook.
- `app/models/photo.py:411-416` can enqueue work for multiple image assets before `app/admin/photo_publication.py:200` commits.

Known:
- The check used a real unbound `AsyncSession` and simulated slow sends. No broker or database was needed. Catching an exception after a broker timeout still leaves the event loop blocked for the duration of the send.

Outcome:
- An async outer commit sends its ordered batch on a worker thread and waits for it to finish. Redis and Celery calls leave the event loop free for other requests. Synchronous commits still send inline.
- A regression test uses a second coroutine to release a waiting send and checks the order of jobs across a savepoint. Another checks that a failed send releases its deduplication claim, logs the error and allows the batch to continue.
- Repeating the three simulated sends on Windows took 454 ms. The independent coroutine ran 28 times during commit with a longest gap of 16 ms.
