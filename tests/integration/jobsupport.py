"""Test-only jobs, and a way to run a real Celery worker against the test Redis.

The jobs leave their traces in Redis (the test database, number 15), which both
the test process and the worker can see.
"""

import asyncio
import os
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from app.jobs import celery_app, job
from app.jobs.broker import redis_client

RUNS = "theoldtown:test:runs"
HERE = Path(__file__).resolve().parent


def runs() -> list[str]:
    return [item.decode() for item in redis_client().lrange(RUNS, 0, -1)]


@job(name="tests.record_run")
async def record_run(marker: str) -> None:
    redis_client().rpush(RUNS, marker)


@job(name="tests.slow_first_time")
async def slow_first_time(marker: str) -> None:
    """Hangs on its first start (for the test to kill the worker); finishes after."""
    starts = redis_client().incr(f"theoldtown:test:starts:{marker}")
    redis_client().rpush(RUNS, f"{marker}:start:{starts}")
    if starts == 1:
        await asyncio.sleep(120)
    redis_client().rpush(RUNS, f"{marker}:done")


WORKER = textwrap.dedent(
    """
    import sys
    from app.jobs import celery_app
    visibility_timeout = float(sys.argv[1])
    celery_app.conf.broker_transport_options = {"visibility_timeout": visibility_timeout}
    celery_app.worker_main(
        ["worker", "--pool=solo", "--loglevel=INFO", "--include=jobsupport",
         "--without-mingle", "--without-gossip"]
    )
    """
)


@contextmanager
def worker(visibility_timeout: float = 3600) -> Iterator[subprocess.Popen[bytes]]:
    """A Celery worker in a subprocess, with the test's settings, killed on exit."""
    env = {**os.environ, "PYTHONPATH": str(HERE)}
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", WORKER, str(visibility_timeout)], env=env
    )
    try:
        yield process
    finally:
        process.kill()
        process.wait(timeout=30)


def unacked_jobs() -> int:
    """Jobs a worker took and has not acknowledged (kombu's Redis bookkeeping)."""
    return int(redis_client().hlen("unacked"))


def restore_unacked(visibility_timeout: float) -> None:
    """Put jobs unacknowledged for longer than `visibility_timeout` back in the queue.

    What a running worker does by itself, but only every 100 seconds or so.
    """
    with celery_app.connection_for_write(
        transport_options={"visibility_timeout": visibility_timeout}
    ) as connection:
        connection.default_channel.qos.restore_visible(num=100)


def wait_for(condition: Callable[[], bool], timeout: float = 60) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return condition()
