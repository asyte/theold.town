"""One persistent asyncio event loop per Celery worker process.

Brought over from the owner's earlier project (`run_async_task` there), with types
added. Celery calls task functions synchronously; `run_async_task` turns an async
task body into a plain function that runs it to completion on the worker's loop.

The loop is kept for the life of the process rather than made per task, so the
database engine's pooled connections, which belong to the loop that opened them,
stay usable from one job to the next. Each new worker process gets a fresh loop
(`worker_process_init`), so nothing is inherited across a fork; with the solo pool
used on Windows in development the worker is a single process and the loop is made
on first use.

The function cannot be called while another event loop is running in the same
thread: run eager jobs in tests from synchronous test functions.
"""

import asyncio
import functools
from collections.abc import Callable, Coroutine
from typing import Any

from celery.signals import worker_process_init

_worker_loop: asyncio.AbstractEventLoop | None = None


def get_worker_loop() -> asyncio.AbstractEventLoop:
    """This worker process's single persistent event loop, created on first use."""
    global _worker_loop
    if _worker_loop is None or _worker_loop.is_closed():
        _worker_loop = asyncio.new_event_loop()
    return _worker_loop


@worker_process_init.connect
def _reset_worker_loop(**kwargs: object) -> None:
    """Give each new worker process a fresh event loop."""
    # Forked children must not inherit the parent's loop or connections.
    global _worker_loop
    _worker_loop = asyncio.new_event_loop()


def run_async_task[**P, T](
    coro_func: Callable[P, Coroutine[Any, Any, T]],
) -> Callable[P, T]:
    """Turn an async task body into a sync callable for Celery."""

    @functools.wraps(coro_func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        """Run the task body to completion on the worker's loop."""
        return get_worker_loop().run_until_complete(coro_func(*args, **kwargs))

    return wrapper
