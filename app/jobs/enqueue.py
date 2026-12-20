"""`enqueue`: how features queue a job. Nothing else should call Celery directly.

A job queued from code that is changing the database is sent only once that
change is committed. A savepoint release passes its jobs to the parent
transaction. Only the outer commit sends them to the worker.
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

from celery import Task
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction
from sqlalchemy.util.concurrency import await_only, in_greenlet

from app.jobs import broker
from app.jobs.runner import MAX_COUNTDOWN

logger = logging.getLogger("app.jobs")

DEDUPE_TTL = 3600
"""Seconds a dedupe key outlives the job's countdown, in case the job is lost."""

# Session.info keeps one queue per transaction for the lifetime of that transaction.
_PENDING = "app.jobs.pending"


@dataclass(frozen=True)
class _Pending:
    task: Task[..., Any]
    args: tuple[Any, ...]
    countdown: float | None
    dedupe_key: str | None


def enqueue(
    task: Task[..., Any],
    *args: Any,
    countdown: float | None = None,
    dedupe_key: str | None = None,
    session: AsyncSession | Session | None = None,
) -> None:
    """Queue `task(*args)` to run in the background.

    - `countdown`: seconds to wait before running it, at most `MAX_COUNTDOWN`.
    - `dedupe_key`: while a job of this task with the same key is waiting to start,
      queue nothing (two tile-area edits in a row queue one regeneration). The key
      is cleared when the job starts or the send fails.
    - `session`: wait for the outer commit. Rolling back the enclosing savepoint
      or transaction drops the job. Starts a transaction if none is open.

    Arguments must be JSON values; this raises `TypeError` now rather than in the
    worker if they are not.
    """
    if countdown is not None and not 0 <= countdown <= MAX_COUNTDOWN:
        raise ValueError(f"countdown must be between 0 and {MAX_COUNTDOWN} seconds")
    json.dumps(args)
    pending = _Pending(task, args, countdown, dedupe_key)
    if session is None:
        _send(pending)
        return
    sync_session = session.sync_session if isinstance(session, AsyncSession) else session
    transaction = sync_session.get_nested_transaction() or sync_session.get_transaction()
    if transaction is None:
        transaction = sync_session.begin()
    if _PENDING not in sync_session.info:
        event.listen(sync_session, "after_commit", _after_commit)
        event.listen(sync_session, "after_transaction_end", _after_transaction_end)
        sync_session.info[_PENDING] = {}
    sync_session.info[_PENDING].setdefault(transaction, []).append(pending)


def _after_commit(session: Session) -> None:
    # SQLAlchemy fires after_commit for a savepoint while it is still current.
    queues: dict[SessionTransaction, list[_Pending]] = session.info[_PENDING]
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is None or transaction not in queues:
        return
    jobs = queues.pop(transaction)
    if transaction.parent is not None:
        queues.setdefault(transaction.parent, []).extend(jobs)
        return
    # AsyncSession runs this synchronous hook in SQLAlchemy's greenlet. Yield
    # back to the loop while one thread sends the batch in order.
    if in_greenlet():
        await_only(asyncio.to_thread(_send_batch, jobs))
    else:
        _send_batch(jobs)


def _send_batch(jobs: list[_Pending]) -> None:
    for pending in jobs:
        try:
            _send(pending)
        except Exception:
            # The data is committed; failing the request now would only mislead.
            # Features whose jobs must run also have a periodic sweep that finds
            # work left undone.
            logger.exception("Could not queue job %s after commit", pending.task.name)


def _after_transaction_end(session: Session, transaction: SessionTransaction) -> None:
    # A commit already moved or sent these jobs. Rollback and close discard them.
    session.info[_PENDING].pop(transaction, None)


def _send(pending: _Pending) -> None:
    options: dict[str, Any] = {}
    if pending.countdown is not None:
        options["countdown"] = pending.countdown
    if pending.dedupe_key is None:
        pending.task.apply_async(pending.args, **options)
        return

    key = broker.dedupe_key(pending.task.name, pending.dedupe_key)
    token = broker.claim(key, int(pending.countdown or 0) + DEDUPE_TTL)
    if token is None:
        logger.debug("Job %s already queued for %r", pending.task.name, pending.dedupe_key)
        return
    headers = {"dedupe_key": key, "dedupe_token": token}
    try:
        pending.task.apply_async(pending.args, headers=headers, **options)
    except Exception:
        broker.release(key, token)
        raise
