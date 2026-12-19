"""The job runner against PostgreSQL, Redis and a real Celery worker."""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Any
from unittest.mock import Mock

import pytest
import pytest_asyncio
from dbsupport import Landmark
from geoalchemy2 import WKTElement
from jobsupport import (
    record_run,
    restore_unacked,
    runs,
    slow_first_time,
    unacked_jobs,
    wait_for,
    worker,
)
from sqlalchemy import NullPool, delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import get_settings
from app.db import SRID, utc_now
from app.jobs import PermanentJobError, broker, enqueue, job, job_session
from app.jobs.asyncio_support import get_worker_loop
from app.jobs.failures import purge_failures
from app.logs import configure_logging
from app.models.job import FailedJob

PREFIX = "jobs-test-"
POINT = "POINT(-83.29 42.64)"


@job(name="tests.integration.rename_landmark")
async def rename_landmark(landmark_id: str, name: str) -> str:
    """Reads a row and writes it back through the shared async session."""
    async with job_session() as session:
        landmark = await session.get(Landmark, uuid.UUID(landmark_id))
        if landmark is None:
            raise PermanentJobError(f"no landmark {landmark_id}")
        old = landmark.name
        landmark.name = name
        await session.commit()
    return old


@job(name="tests.integration.always_fails", max_retries=2)
async def always_fails(item_id: str) -> None:
    raise RuntimeError(f"cannot process {item_id}")


@job(name="tests.integration.invalid_value", max_retries=1)
async def invalid_value() -> None:
    async with job_session() as session:
        await session.execute(
            text("SELECT CAST(CAST(:value AS text) AS integer)"),
            {"value": "private-job@example.org"},
        )


def run[T](coro: Any) -> T:
    """Run a coroutine on the worker loop, where the eager jobs ran."""
    result: T = get_worker_loop().run_until_complete(coro)
    return result


async def _clean() -> None:
    async with job_session() as session:
        await session.execute(delete(Landmark).where(Landmark.name.startswith(PREFIX)))
        await session.execute(delete(FailedJob).where(FailedJob.task_name.startswith("tests.")))
        await session.commit()


@pytest.fixture
def clean_rows(database_url: str, eager_jobs: None) -> Iterator[None]:
    run(_clean())
    yield
    run(_clean())


def test_job_reads_and_writes_the_database(clean_rows: None) -> None:
    async def add() -> uuid.UUID:
        async with job_session() as session:
            landmark = Landmark(name=f"{PREFIX}old", location=WKTElement(POINT, srid=SRID))
            session.add(landmark)
            await session.commit()
            return landmark.id

    landmark_id = run(add())
    result = rename_landmark.apply_async((str(landmark_id), f"{PREFIX}new"))
    assert result.get() == f"{PREFIX}old"

    async def name() -> str | None:
        async with job_session() as session:
            return await session.scalar(select(Landmark.name).where(Landmark.id == landmark_id))

    assert run(name()) == f"{PREFIX}new"


def test_failed_job_is_recorded(clean_rows: None) -> None:
    enqueue(always_fails, "photo-9")

    async def failures() -> list[FailedJob]:
        async with job_session() as session:
            query = select(FailedJob).where(FailedJob.task_name == "tests.integration.always_fails")
            return list(await session.scalars(query))

    [failure] = run(failures())
    assert failure.args == ["photo-9"]
    assert failure.kwargs == {}
    assert failure.attempts == 3
    assert failure.error_type == "RuntimeError"
    assert failure.error_message == "cannot process photo-9"
    assert "RuntimeError" in failure.traceback
    assert failure.failed_at <= utc_now()


def test_database_failure_keeps_values_out_of_job_logs_and_records(
    clean_rows: None, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    configure_logging(get_settings())
    # Eager tests don't run the worker's setup hook, which silences Celery's own lines.
    with caplog.at_level(logging.CRITICAL, logger="celery.app.trace"):
        enqueue(invalid_value)
    err = capsys.readouterr().err
    assert "will retry" in err
    assert "failed after 2 attempt(s)" in err
    assert "22P02" in err
    assert "private-job" not in err

    async def failed_job() -> FailedJob:
        async with job_session() as session:
            query = select(FailedJob).where(FailedJob.task_name == invalid_value.name)
            return (await session.scalars(query)).one()

    failure = run(failed_job())
    assert "22P02" in failure.error_message
    assert "private-job" not in failure.error_message
    assert failure.traceback == ""


def test_old_failures_are_purged(clean_rows: None) -> None:
    async def scenario() -> tuple[int, list[str]]:
        async with job_session() as session:
            for name, age in (("tests.old", 91), ("tests.recent", 1)):
                session.add(
                    FailedJob(
                        task_name=name,
                        task_id=str(uuid.uuid4()),
                        args=[],
                        kwargs={},
                        attempts=1,
                        error_type="RuntimeError",
                        error_message="",
                        traceback="",
                        failed_at=utc_now() - timedelta(days=age),
                    )
                )
            await session.commit()
        deleted = await purge_failures()
        async with job_session() as session:
            names = await session.scalars(
                select(FailedJob.task_name).where(FailedJob.task_name.startswith("tests."))
            )
            return deleted, list(names)

    deleted, left = run(scenario())
    assert deleted >= 1
    assert left == ["tests.recent"]


# --- Sending after commit -----------------------------------------------------------


@pytest_asyncio.fixture
async def session(database_url: str) -> AsyncIterator[AsyncSession]:
    """A real session (real commits), on its own engine, for this test's loop."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session
            await session.execute(delete(Landmark).where(Landmark.name.startswith(PREFIX)))
            await session.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Jobs handed to Celery, captured instead of sent."""
    captured: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        rename_landmark, "apply_async", lambda args, **options: captured.append(args)
    )
    return captured


def _landmark(name: str) -> Landmark:
    return Landmark(name=f"{PREFIX}{name}", location=WKTElement(POINT, srid=SRID))


@pytest.mark.asyncio
async def test_job_is_sent_only_after_commit(
    session: AsyncSession, sent: list[tuple[Any, ...]]
) -> None:
    landmark = _landmark("a")
    session.add(landmark)
    await session.flush()
    enqueue(rename_landmark, str(landmark.id), "b", session=session)
    assert sent == []
    await session.commit()
    assert sent == [(str(landmark.id), "b")]
    # Sent once: a later commit sends nothing more.
    await session.commit()
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_job_queued_in_a_rolled_back_transaction_never_runs(
    session: AsyncSession, sent: list[tuple[Any, ...]]
) -> None:
    landmark = _landmark("rolled-back")
    session.add(landmark)
    await session.flush()
    enqueue(rename_landmark, str(landmark.id), "b", session=session)
    await session.rollback()
    await session.commit()
    assert sent == []
    count = await session.scalar(
        select(func.count()).select_from(Landmark).where(Landmark.id == landmark.id)
    )
    assert count == 0


@pytest.mark.asyncio
async def test_rolled_back_savepoint_keeps_only_the_outer_job(
    session: AsyncSession, sent: list[tuple[Any, ...]]
) -> None:
    enqueue(rename_landmark, "x", "y", session=session)
    async with session.begin_nested() as savepoint:
        session.add(_landmark("savepoint"))
        await session.flush()
        enqueue(rename_landmark, "x", "discarded", session=session)
        await savepoint.rollback()
    await session.commit()
    assert sent == [("x", "y")]


# --- Dedupe keys (Redis) --------------------------------------------------------------


def test_failed_publish_allows_retry_and_late_delivery_keeps_its_claim(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = Mock(side_effect=[ConnectionError("send failed"), None])
    monkeypatch.setattr(record_run, "apply_async", publish)
    with pytest.raises(ConnectionError, match="send failed"):
        enqueue(record_run, "first", dedupe_key="m1")
    enqueue(record_run, "retry", dedupe_key="m1")
    assert publish.call_count == 2

    # The broker may have received the first message despite the error.
    first, retry = publish.call_args_list
    record_run.apply(("first",), headers=first.kwargs["headers"]).get()
    assert runs() == ["first"]
    enqueue(record_run, "duplicate", dedupe_key="m1")
    assert publish.call_count == 2
    record_run.apply(("retry",), headers=retry.kwargs["headers"]).get()
    assert runs() == ["first", "retry"]
    assert not broker.redis_client().exists(broker.dedupe_key(record_run.name, "m1"))


def test_failed_publish_leaves_a_replacement_claim_alone(
    redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = broker.dedupe_key(record_run.name, "m1")

    def fail(*args: Any, **options: Any) -> None:
        # Another sender claimed the key before the original send returned.
        broker.redis_client().set(key, "newer", ex=60)
        raise ConnectionError("send failed")

    monkeypatch.setattr(record_run, "apply_async", fail)
    with pytest.raises(ConnectionError, match="send failed"):
        enqueue(record_run, "first", dedupe_key="m1")
    assert broker.redis_client().get(key) == b"newer"


def test_job_queued_before_tokens_only_releases_a_legacy_claim(redis_url: str) -> None:
    key = broker.dedupe_key(record_run.name, "m1")
    client = broker.redis_client()
    client.set(key, "1", ex=60)
    record_run.apply(("first",), headers={"dedupe_key": key}).get()
    assert not client.exists(key)

    client.set(key, "newer", ex=60)
    record_run.apply(("redelivery",), headers={"dedupe_key": key}).get()
    assert client.get(key) == b"newer"


def test_dedupe_key_collapses_duplicate_pending_jobs(
    redis_url: str, sent: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    headers: list[Any] = []
    monkeypatch.setattr(
        rename_landmark,
        "apply_async",
        lambda args, **options: (sent.append(args), headers.append(options.get("headers"))),
    )
    enqueue(rename_landmark, "m1", "first", dedupe_key="m1", countdown=60)
    enqueue(rename_landmark, "m1", "second", dedupe_key="m1", countdown=60)
    enqueue(rename_landmark, "m2", "other", dedupe_key="m2")
    assert sent == [("m1", "first"), ("m2", "other")]

    # When the job starts, its key is cleared and the next edit queues a new run.
    from app.jobs.runner import JobTask

    key = headers[0]["dedupe_key"]
    assert broker.redis_client().exists(key)
    task: JobTask[..., Any] = rename_landmark
    task.push_request(**headers[0], is_eager=True, id="t1")
    try:
        with pytest.raises(PermanentJobError):  # no such landmark: the body still ran
            task("00000000-0000-0000-0000-000000000000", "x")
    finally:
        task.pop_request()
    assert not broker.redis_client().exists(key)
    enqueue(rename_landmark, "m1", "third", dedupe_key="m1")
    assert sent[-1] == ("m1", "third")


# --- A real worker --------------------------------------------------------------------


def test_worker_runs_an_enqueued_job_once(redis_url: str) -> None:
    with worker():
        enqueue(record_run, "once", dedupe_key="once")
        assert wait_for(lambda: runs() == ["once"])
        assert not broker.redis_client().exists(broker.dedupe_key(record_run.name, "once"))
        # Nothing runs it a second time.
        assert not wait_for(lambda: len(runs()) > 1, timeout=3)


def test_worker_killed_mid_job_leaves_the_job_to_run_again(redis_url: str) -> None:
    # A short visibility timeout, so Redis hands the unacknowledged job out again
    # within the test rather than hours later.
    visibility_timeout = 3
    with worker(visibility_timeout) as first:
        enqueue(slow_first_time, "k")
        assert wait_for(lambda: runs() == ["k:start:1"])
        first.kill()
        first.wait(timeout=30)
    # The job was never acknowledged, so Redis still holds it.
    assert unacked_jobs() == 1
    # Once it is older than the visibility timeout, workers put it back in the
    # queue; they check every 100 seconds or so, so do it for them now.
    time.sleep(visibility_timeout + 1)
    restore_unacked(visibility_timeout)
    with worker(visibility_timeout):
        assert wait_for(lambda: "k:done" in runs(), timeout=60), runs()
    assert runs() == ["k:start:1", "k:start:2", "k:done"]


def test_purge_job_runs(clean_rows: None) -> None:
    from app.jobs.builtin import purge_old_failed_jobs

    assert purge_old_failed_jobs.apply().get() >= 0


def test_session_purge_job_runs(clean_rows: None) -> None:
    from app.auth.jobs import purge_expired_sessions

    assert purge_expired_sessions.apply().get() >= 0


def test_security_event_purge_job_runs(clean_rows: None) -> None:
    from app.auth.jobs import purge_old_security_events

    assert purge_old_security_events.apply().get() >= 0


# --- Start counts (Redis) -------------------------------------------------------------


def _start_as_worker(task_id: str) -> Any:
    """Call the job as a worker would (not eager), with the given task ID."""
    task: Any = record_run
    task.push_request(id=task_id, is_eager=False, retries=0)
    try:
        return task("counted")
    finally:
        task.pop_request()


def test_job_that_keeps_losing_its_worker_stops(redis_url: str) -> None:
    from app.jobs.runner import DEFAULT_MAX_RETRIES, REDELIVERY_ALLOWANCE

    allowed = DEFAULT_MAX_RETRIES + 1 + REDELIVERY_ALLOWANCE
    broker.redis_client().set(f"{broker.KEY_PREFIX}starts:lost", allowed - 1)
    _start_as_worker("lost")  # the last start allowed runs
    assert runs() == ["counted"]

    broker.redis_client().set(f"{broker.KEY_PREFIX}starts:lost", allowed)
    with pytest.raises(PermanentJobError, match="started"):
        _start_as_worker("lost")
    assert runs() == ["counted"]


def test_finished_job_forgets_its_starts(redis_url: str) -> None:
    broker.redis_client().set(f"{broker.KEY_PREFIX}starts:done-id", 1)
    task: Any = record_run
    task.push_request(id="done-id", is_eager=False)
    try:
        task.on_success(None, "done-id", (), {})
    finally:
        task.pop_request()
    assert not broker.redis_client().exists(f"{broker.KEY_PREFIX}starts:done-id")
