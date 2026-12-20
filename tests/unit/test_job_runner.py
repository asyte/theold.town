"""The job runner without a database or Redis: configuration, retries, `enqueue`."""

import asyncio
import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import Mock, call

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

import app.jobs.failures
from app.jobs import PermanentJobError, celery_app, enqueue, job
from app.jobs.__main__ import main as jobs_cli
from app.jobs.asyncio_support import get_worker_loop
from app.jobs.runner import (
    DEFAULT_MAX_RETRIES,
    HARD_LIMIT_GRACE,
    MAX_COUNTDOWN,
    MAX_TIME_LIMIT,
    RETRY_BACKOFF,
    VISIBILITY_TIMEOUT,
    JobTask,
)

CALLS: list[Any] = []


@job(name="tests.unit.add")
async def add(a: int, b: int) -> int:
    CALLS.append(("add", a, b))
    return a + b


@job(name="tests.unit.always_fails", max_retries=3)
async def always_fails(item_id: str) -> None:
    CALLS.append(("always_fails", item_id))
    raise RuntimeError(f"cannot process {item_id}")


@job(name="tests.unit.fails_twice")
async def fails_twice() -> str:
    CALLS.append("fails_twice")
    if len(CALLS) < 3:
        raise ConnectionError("try again")
    return "done"


@job(name="tests.unit.permanent")
async def permanent() -> None:
    CALLS.append("permanent")
    raise PermanentJobError("the photo is gone")


@job(name="tests.unit.interrupted")
async def interrupted(cleanup_fails: bool) -> None:
    ready = asyncio.Event()
    asyncio.get_running_loop().call_soon(ready.set)
    CALLS.append("started")
    try:
        await ready.wait()
        CALLS.append("resumed")
    finally:
        await asyncio.sleep(0)
        CALLS.append("cleanup")
        if cleanup_fails:
            raise RuntimeError("cleanup failed")


@job(name="tests.unit.private", private_args=True, max_retries=0)
async def private(email: str) -> None:
    raise RuntimeError("no")


@pytest.fixture
def calls() -> Iterator[list[Any]]:
    CALLS.clear()
    yield CALLS
    CALLS.clear()


@pytest.fixture
def failures(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Failure records, captured instead of written to the database."""
    recorded: list[dict[str, Any]] = []

    async def record(**fields: Any) -> None:
        recorded.append(fields)

    monkeypatch.setattr(app.jobs.failures, "record_failure", record)
    return recorded


@pytest.fixture
def retry_delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The delay asked for on each retry (eager runs retry at once)."""
    delays: list[float] = []
    original = JobTask.retry

    def retry(self: JobTask[..., Any], *args: Any, **kwargs: Any) -> Any:
        delays.append(kwargs["countdown"])
        return original(self, *args, **kwargs)

    monkeypatch.setattr(JobTask, "retry", retry)
    return delays


# --- Configuration ------------------------------------------------------------------


def test_importing_reads_no_settings() -> None:
    # Importing app.jobs (the web app does) must not configure Celery: that would
    # read settings and fix the broker at import time.
    import subprocess
    import sys

    code = "import app.jobs, app.main; print(app.jobs.celery_app.configured)"
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"


def test_configuration() -> None:
    conf = celery_app.conf
    assert conf.broker_url == "redis://localhost:6379/15"
    assert conf.task_serializer == "json"
    assert conf.accept_content == ["json"]
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_ignore_result is True
    assert conf.broker_transport_options["visibility_timeout"] == VISIBILITY_TIMEOUT
    # A job is redelivered only if it outlasts the visibility timeout.
    assert VISIBILITY_TIMEOUT > MAX_TIME_LIMIT + HARD_LIMIT_GRACE + MAX_COUNTDOWN


def test_periodic_jobs_exist() -> None:
    celery_app.loader.import_default_modules()
    schedule = celery_app.conf.beat_schedule
    assert schedule
    for entry in schedule.values():
        assert entry["task"] in celery_app.tasks


def test_job_options() -> None:
    assert isinstance(add, JobTask)
    assert add.name == "tests.unit.add"
    assert add.max_retries == DEFAULT_MAX_RETRIES
    assert always_fails.max_retries == 3
    assert add.soft_time_limit == 600
    assert add.time_limit == 600 + HARD_LIMIT_GRACE
    assert private.private_args is True


def test_time_limit_is_bounded() -> None:
    with pytest.raises(ValueError, match="time_limit"):
        job(time_limit=MAX_TIME_LIMIT + 1)


# --- Running (eager) ----------------------------------------------------------------


def test_job_runs_once(eager_jobs: None, calls: list[Any]) -> None:
    enqueue(add, 2, 3)
    assert calls == [("add", 2, 3)]


def test_failing_job_retries_with_backoff_then_records_failure(
    eager_jobs: None,
    calls: list[Any],
    failures: list[dict[str, Any]],
    retry_delays: list[float],
) -> None:
    enqueue(always_fails, "photo-1")

    assert calls == [("always_fails", "photo-1")] * 4  # first attempt and 3 retries
    # The last entry is the retry that found the attempts used up.
    assert retry_delays[:3] == [RETRY_BACKOFF, 2 * RETRY_BACKOFF, 4 * RETRY_BACKOFF]
    [failure] = failures
    assert failure["task_name"] == "tests.unit.always_fails"
    assert failure["args"] == ["photo-1"]
    assert failure["attempts"] == 4
    assert str(failure["exc"]) == "cannot process photo-1"
    assert "RuntimeError" in failure["traceback"]


def test_job_that_recovers_leaves_no_failure(
    eager_jobs: None, calls: list[Any], failures: list[dict[str, Any]]
) -> None:
    enqueue(fails_twice)
    assert calls == ["fails_twice"] * 3
    assert failures == []


def test_permanent_error_is_not_retried(
    eager_jobs: None, calls: list[Any], failures: list[dict[str, Any]]
) -> None:
    enqueue(permanent)
    assert calls == ["permanent"]
    assert [f["attempts"] for f in failures] == [1]


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_soft_timeout_drains_job_before_failure_and_next_job(
    eager_jobs: None, calls: list[Any], monkeypatch: pytest.MonkeyPatch, cleanup_fails: bool
) -> None:
    loop = get_worker_loop()
    run_forever = loop.run_forever
    timeout = SoftTimeLimitExceeded()

    def interrupt_after_one_turn() -> None:
        # Simulate a signal outside the suspended coroutine, before its I/O is ready.
        monkeypatch.setattr(loop, "run_forever", run_forever)
        loop.call_soon(loop.stop)
        run_forever()
        raise timeout

    async def record(**fields: Any) -> None:
        calls.append(("failed", fields["exc"], fields["attempts"]))

    monkeypatch.setattr(loop, "run_forever", interrupt_after_one_turn)
    monkeypatch.setattr(app.jobs.failures, "record_failure", record)
    enqueue(interrupted, cleanup_fails)
    enqueue(add, 2, 3)

    assert calls == ["started", "cleanup", ("failed", timeout, 1), ("add", 2, 3)]
    assert get_worker_loop() is loop
    assert not asyncio.all_tasks(loop)


def test_private_arguments_are_not_recorded(
    eager_jobs: None, failures: list[dict[str, Any]]
) -> None:
    enqueue(private, "someone@example.com")
    [failure] = failures
    assert failure["args"] is None
    assert failure["kwargs"] is None


def test_job_logs_with_its_id(eager_jobs: None, caplog: pytest.LogCaptureFixture) -> None:
    from app.jobs.builtin import ping
    from app.logs import RequestIdFilter

    caplog.handler.addFilter(RequestIdFilter())
    with caplog.at_level("INFO", logger="app.jobs"):
        enqueue(ping, "hello")
    [line] = [r for r in caplog.records if r.getMessage() == "ping: hello"]
    assert line.request_id.startswith("job-")  # type: ignore[attr-defined]


# --- enqueue ------------------------------------------------------------------------


def test_enqueue_refuses_arguments_that_are_not_json() -> None:
    with pytest.raises(TypeError):
        enqueue(add, object(), 1)


@pytest.mark.parametrize("countdown", [-1, MAX_COUNTDOWN + 1])
def test_enqueue_refuses_countdown_out_of_range(countdown: float) -> None:
    with pytest.raises(ValueError, match="countdown"):
        enqueue(add, 1, 2, countdown=countdown)


def test_enqueue_passes_countdown(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(add, "apply_async", lambda args, **options: sent.append((args, options)))
    enqueue(add, 1, 2, countdown=30)
    enqueue(add, 3, 4)
    assert sent == [((1, 2), {"countdown": 30}), ((3, 4), {})]


@pytest.mark.asyncio
async def test_other_coroutines_run_while_commit_sends_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    sent: list[tuple[int, int]] = []

    def send(args: tuple[int, int]) -> None:
        if args == (1, 2):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(timeout=5):
                return
        sent.append(args)

    async def unblock_send() -> None:
        await asyncio.wait_for(started.wait(), timeout=5)
        release.set()

    monkeypatch.setattr(add, "apply_async", send)
    async with AsyncSession() as session:
        # Model hooks queue through the synchronous side of the async session.
        enqueue(add, 1, 2, session=session.sync_session)
        async with session.begin_nested():
            enqueue(add, 3, 4, session=session)
        assert sent == []
        await asyncio.gather(session.commit(), unblock_send())
        assert sent == [(1, 2), (3, 4)]


@pytest.mark.asyncio
async def test_failed_send_releases_claim_and_continues_batch(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.jobs import broker

    key = broker.dedupe_key(add.name, "same")
    release = Mock()
    send = Mock(side_effect=[ConnectionError("send failed"), None])
    monkeypatch.setattr(broker, "claim", Mock(side_effect=["first", "retry", None]))
    monkeypatch.setattr(broker, "release", release)
    monkeypatch.setattr(add, "apply_async", send)
    async with AsyncSession() as session, session.begin():
        for value in range(3):
            enqueue(add, value, 1, session=session, dedupe_key="same")

    release.assert_called_once_with(key, "first")
    assert send.call_args_list == [
        call((0, 1), headers={"dedupe_key": key, "dedupe_token": "first"}),
        call((1, 1), headers={"dedupe_key": key, "dedupe_token": "retry"}),
    ]
    assert f"Could not queue job {add.name} after commit" in caplog.text


def test_released_savepoint_waits_for_outer_commit(eager_jobs: None, calls: list[Any]) -> None:
    with Session() as session, session.begin():
        enqueue(add, 1, 2, session=session)
        with session.begin_nested():
            enqueue(add, 3, 4, session=session)
        assert calls == []
        enqueue(add, 5, 6, session=session)
    assert calls == [("add", 1, 2), ("add", 3, 4), ("add", 5, 6)]


def test_outer_rollback_discards_released_jobs(eager_jobs: None, calls: list[Any]) -> None:
    with Session() as session:
        enqueue(add, 1, 2, session=session)
        with session.begin_nested():
            enqueue(add, 3, 4, session=session)
        session.rollback()
        session.commit()
    assert calls == []


def test_savepoint_rollback_discards_only_its_jobs(eager_jobs: None, calls: list[Any]) -> None:
    with Session() as session, session.begin():
        enqueue(add, 1, 2, session=session)
        with session.begin_nested() as savepoint:
            enqueue(add, 3, 4, session=session)
            with session.begin_nested():
                enqueue(add, 5, 6, session=session)
            savepoint.rollback()
        enqueue(add, 7, 8, session=session)
    assert calls == [("add", 1, 2), ("add", 7, 8)]


def test_closed_session_drops_jobs_before_reuse(eager_jobs: None, calls: list[Any]) -> None:
    session = Session()
    with session:
        enqueue(add, 1, 2, session=session)
    with session, session.begin():
        enqueue(add, 3, 4, session=session)
    assert calls == [("add", 3, 4)]


# --- Command line -------------------------------------------------------------------


def test_cli_lists_jobs(capsys: pytest.CaptureFixture[str]) -> None:
    assert jobs_cli(["list"]) == 0
    names = capsys.readouterr().out.split()
    assert "app.jobs.ping" in names
    assert "app.jobs.purge_old_failed_jobs" in names


def test_cli_queues_jobs(eager_jobs: None, calls: list[Any]) -> None:
    assert jobs_cli(["enqueue", "tests.unit.add", "4", "5"]) == 0
    assert jobs_cli(["ping", "hi"]) == 0
    assert calls == [("add", 4, 5)]


def test_cli_refuses_unknown_job(capsys: pytest.CaptureFixture[str]) -> None:
    assert jobs_cli(["enqueue", "no.such.job"]) == 2
    assert "No job named" in capsys.readouterr().err


# --- Redis trouble ------------------------------------------------------------------


def test_bookkeeping_survives_redis_trouble(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import redis

    from app.jobs import broker

    class Broken:
        def __getattr__(self, name: str) -> Any:
            raise redis.ConnectionError("Redis is down")

    monkeypatch.setattr(broker, "redis_client", Broken)
    broker.release("key", "token")
    assert broker.count_start("id") is None
    broker.forget_starts("id")
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 3
