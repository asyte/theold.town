"""The Celery app, the base class of every job, and the `job` decorator.

The Celery configuration is read lazily from `app.jobs.celeryconfig`, the first
time Celery needs it, so importing this module (the web app does, to enqueue)
neither reads settings nor connects to Redis.
"""

import logging
import pkgutil
import time
from collections.abc import Callable, Coroutine
from typing import Any, cast

from billiard.einfo import ExceptionInfo
from celery import Celery, Task
from celery.exceptions import SoftTimeLimitExceeded
from celery.signals import setup_logging
from sqlalchemy.ext.asyncio import AsyncSession

import app
from app.config import get_settings
from app.db import get_sessionmaker
from app.jobs import broker
from app.jobs.asyncio_support import get_worker_loop, run_async_task
from app.logs import bind_request_id, configure_logging, reset_request_id

logger = logging.getLogger("app.jobs")

# --- Limits -------------------------------------------------------------------------
# Redis redelivers a job that has not been acknowledged within the visibility
# timeout. Jobs are acknowledged when they finish (acks_late), so the timeout must
# be longer than the slowest job and than the longest wait before a job runs
# (countdowns, retry delays): otherwise a second worker starts the same job.

DEFAULT_TIME_LIMIT = 10 * 60
"""Seconds a job may run before `SoftTimeLimitExceeded` is raised in it."""
MAX_TIME_LIMIT = 3 * 3600
"""The most any job may ask for: tile extraction (M1.027), the slowest job."""
HARD_LIMIT_GRACE = 60
"""Seconds after the soft limit before the worker process is killed (Linux only)."""
MAX_COUNTDOWN = 3600
"""The longest delay `enqueue` and retries may ask for."""
VISIBILITY_TIMEOUT = MAX_TIME_LIMIT + HARD_LIMIT_GRACE + MAX_COUNTDOWN + 600

DEFAULT_MAX_RETRIES = 4
"""Retries after the first attempt, so five attempts in all."""
RETRY_BACKOFF = 30
"""Seconds before the first retry; doubled for each one after (30, 60, 120, 240)."""
REDELIVERY_ALLOWANCE = 2
"""Starts beyond the attempts above, for a worker lost mid-job (killed, restarted)."""


# celery-types makes Task generic for mypy, but Celery's class takes no type
# arguments at run time: let `Task[P, R]` mean `Task`, as celery-types advises.
# Must run before any `Task[...]` is evaluated; app.jobs imports this module first.
Task.__class_getitem__ = classmethod(lambda cls, *args, **kwargs: cls)  # type: ignore[attr-defined]


class PermanentJobError(Exception):
    """Raise in a job when trying again cannot help (the photo it was for is gone):
    the job fails at once, without retries, and is recorded as failed."""


class JobTask[**P, R](Task[P, R]):
    """The base of every job: retries, dedupe keys, failure records.

    Set per job through `job(...)`: `max_retries`, the time limits and
    `private_args`.
    """

    autoretry_for = (Exception,)
    dont_autoretry_for = (PermanentJobError, SoftTimeLimitExceeded)
    retry_backoff = RETRY_BACKOFF
    retry_backoff_max = MAX_COUNTDOWN
    retry_jitter = False
    max_retries = DEFAULT_MAX_RETRIES
    # Whether the job's arguments may carry personal data: if so they are left out
    # of the failed-job record. Better still, pass IDs, not personal data.
    private_args = False

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R:
        request = self.request
        if key := _header(request, "dedupe_key"):
            # From now on an identical enqueue queues a new run: whatever this one
            # reads has already been read by the time a later change is made.
            # Messages queued before tokens were introduced used "1" in Redis.
            broker.release(key, _header(request, "dedupe_token") or "1")
        if not request.is_eager and request.id:
            starts = broker.count_start(request.id)
            if starts is not None and starts > (self.max_retries or 0) + 1 + REDELIVERY_ALLOWANCE:
                raise PermanentJobError(
                    f"started {starts} times without finishing; the worker was "
                    "probably lost each time"
                )
        token = bind_request_id(f"job-{request.id[:8]}") if request.id else None
        try:
            started = time.monotonic()
            logger.info(
                "Job %s [%s] started (attempt %d)", self.name, request.id, request.retries + 1
            )
            result = super().__call__(*args, **kwargs)
            logger.info(
                "Job %s [%s] finished in %.2fs", self.name, request.id, time.monotonic() - started
            )
            return result
        finally:
            if token is not None:
                reset_request_id(token)

    def on_retry(
        self,
        exc: Exception,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: ExceptionInfo,
    ) -> None:
        logger.warning(
            "Job %s [%s] failed (attempt %d of %d), will retry: %s: %s",
            self.name,
            task_id,
            self.request.retries + 1,
            (self.max_retries or 0) + 1,
            type(exc).__name__,
            exc,
        )

    def on_failure(
        self,
        exc: Exception,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: ExceptionInfo,
    ) -> None:
        from app.jobs.failures import record_failure

        attempts = self.request.retries + 1
        logger.error(
            "Job %s [%s] failed after %d attempt(s): %s: %s",
            self.name,
            task_id,
            attempts,
            type(exc).__name__,
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        if not self.request.is_eager:
            broker.forget_starts(task_id)
        try:
            get_worker_loop().run_until_complete(
                record_failure(
                    task_name=self.name,
                    task_id=task_id,
                    args=None if self.private_args else list(args or ()),
                    kwargs=None if self.private_args else dict(kwargs or {}),
                    attempts=attempts,
                    exc=exc,
                    traceback=str(einfo.traceback or ""),
                )
            )
        except Exception:
            logger.exception("Could not record the failure of job %s [%s]", self.name, task_id)

    def on_success(
        self, retval: R, task_id: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        if not self.request.is_eager:
            broker.forget_starts(task_id)


def _header(request: Any, name: str) -> str | None:
    """A custom header sent with the job (`apply_async(headers=...)`).

    Celery puts custom headers on the request itself for messages from a broker and
    in `request.headers` for eager runs; look in both.
    """
    value = getattr(request, name, None)
    if value is None:
        value = (getattr(request, "headers", None) or {}).get(name)
    return value if isinstance(value, str) else None


def _feature_packages() -> list[str]:
    """`app.<area>` packages, searched for a `jobs` module holding their jobs."""
    return [
        f"app.{module.name}"
        for module in pkgutil.iter_modules(app.__path__)
        if module.ispkg and module.name != "jobs"
    ]


celery_app = Celery("theoldtown", task_cls=JobTask, include=["app.jobs.builtin"])
celery_app.config_from_object("app.jobs.celeryconfig")
# Each feature keeps its jobs in app/<area>/jobs.py; they are found when the
# worker starts (or `celery_app.loader.import_default_modules()` is called).
celery_app.autodiscover_tasks(_feature_packages, related_name="jobs")


def job[**P, R](
    *,
    name: str | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    time_limit: int = DEFAULT_TIME_LIMIT,
    private_args: bool = False,
) -> Callable[[Callable[P, Coroutine[Any, Any, R]]], JobTask[P, R]]:
    """Make an async function a background job. Queue it with `enqueue`.

        @job()
        async def make_web_copies(photo_id: str) -> None:
            async with job_session() as session:
                ...

    Arguments must be JSON values (pass IDs as strings, not objects) and should
    not be personal data; if they must be, set `private_args=True` so they stay
    out of the failed-job record. Jobs must be idempotent: a job can run again
    after a crash or a retry, part-way through or after finishing.

    `name` defaults to the module and function name; give one if the function may
    be moved, since queued jobs are found by name. `time_limit` is in seconds, at
    most `MAX_TIME_LIMIT`.
    """
    if not 0 < time_limit <= MAX_TIME_LIMIT:
        raise ValueError(f"time_limit must be between 1 and {MAX_TIME_LIMIT} seconds")

    def decorate(func: Callable[P, Coroutine[Any, Any, R]]) -> JobTask[P, R]:
        register = celery_app.task(
            name=name or f"{func.__module__}.{func.__qualname__}",
            base=JobTask,
            max_retries=max_retries,
            soft_time_limit=time_limit,
            time_limit=time_limit + HARD_LIMIT_GRACE,
            private_args=private_args,
        )
        task = register(run_async_task(func))
        return cast(JobTask[P, R], task)

    return decorate


def job_session() -> AsyncSession:
    """A database session from the worker loop's engine.

    async with job_session() as session:
        ...
        await session.commit()
    """
    return get_sessionmaker(get_settings())()


# --- Worker logging -------------------------------------------------------------------

CELERY_JOB_LOGGERS = ("celery.app.trace", "celery.worker.strategy")


@setup_logging.connect
def _setup_logging(**kwargs: object) -> None:
    """Log as the web app does (JSON in production) instead of Celery's format."""
    configure_logging(get_settings())
    # Celery's own line for each job received, retried, finished or failed carries
    # its arguments and return value, in the message and in a `data` field. Leave
    # them out: JobTask logs those events without either.
    for name in CELERY_JOB_LOGGERS:
        logging.getLogger(name).setLevel(logging.CRITICAL)
