"""Background jobs: Celery with Redis as the broker.

Work that should not hold up a request (web copies of images, map tiles, email,
imports) runs in a Celery worker. Jobs are async functions and use the web
app's database settings with a connection pool on the worker's event loop.

Writing a job: put it in `app/<area>/jobs.py`, where the worker finds it.

    from app.jobs import job, job_session

    @job()
    async def make_web_copies(photo_id: str) -> None:
        async with job_session() as session:
            ...
            await session.commit()

Queueing it, after the change it depends on is committed:

    from app.jobs import enqueue

    enqueue(make_web_copies, str(photo.id), session=session)
    await session.commit()  # the job is sent now

Rules for jobs:

- Idempotent: a job may run more than once, after a crash part-way through or
  after a retry, and must leave things right each time.
- Arguments are JSON values and not personal data: pass IDs (see `job`).
- A failure is retried with growing delays (`RETRY_BACKOFF`); after the last
  attempt it is logged and recorded in the `failed_job` table. Raise
  `PermanentJobError` to fail at once.
- Jobs on a schedule are listed in `celeryconfig.beat_schedule`.

Running: `Procfile.dev` starts a worker (`--pool=solo`, as Celery's default pool
does not work on Windows) and beat; production runs both as systemd services with
the default prefork pool. Jobs must not rely on fork or other Linux-only behaviour.
`python -m app.jobs` lists jobs and queues one by name.

Tests: set `celery_app.conf.task_always_eager = True` to run jobs in the test
process (from synchronous tests: see `asyncio_support`).
"""

from app.jobs.enqueue import enqueue
from app.jobs.runner import JobTask, PermanentJobError, celery_app, job, job_session

__all__ = ["JobTask", "PermanentJobError", "celery_app", "enqueue", "job", "job_session"]
