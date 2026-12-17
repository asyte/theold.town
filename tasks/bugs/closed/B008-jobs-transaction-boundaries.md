B008: Queued jobs can run before commit or survive a rollback
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/46
Found: 2026-12-16, M1.011

Occurrences:
- 2026-12-16, M1.011. Start a SQLAlchemy transaction, enqueue a job with the session, release a nested savepoint and roll back the outer transaction. Also try enqueueing inside a savepoint, rolling it back and committing the outer transaction.

Error Lines:
- A recording task received one `apply_async` call in each case. Neither operation committed the work the job depends on.

Evidence before the fix:
- `app/jobs/enqueue.py:67-89` used one pending list per session. Every `after_commit` drained it and only an outer soft rollback cleared it.
- `tests/integration/test_job_worker.py:207-215` checked that a job queued before a rolled-back savepoint survived, but did not cover these two cases.

Known:
- Reproduced with SQLAlchemy `Session` and a mock task, without a broker. Releasing a savepoint sends jobs before the outer commit. A pending job also survived closing and reusing an uncommitted session.

Unknown:
- Which deployed jobs have actually been sent for discarded work.

Outcome:
- Each transaction owns its pending jobs. Releasing a savepoint appends its jobs to the parent queue in order. Only the outer commit sends jobs to Celery.
- Rollback and close discard the affected queue. If the session is idle, `enqueue` starts a transaction so closing the session also drops jobs queued before the first database operation.
- Four unit tests cover release, outer rollback, nested rollback and session reuse. The PostgreSQL test checks that rolling back a savepoint drops the inner job and keeps the outer job. All five cases failed before the fix.
