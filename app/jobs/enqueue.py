"""`enqueue`: how features queue a job. Nothing else should call Celery directly.

A job queued from code that is changing the database is sent only once that
change is committed: pass the session, and the job waits for the session's next
commit. Otherwise a worker could look for a row before it is visible, or for one
that was rolled back. If the session rolls back instead, the job is dropped.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any

from celery import Task
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, SessionTransaction

from app.jobs import broker
from app.jobs.runner import MAX_COUNTDOWN

logger = logging.getLogger("app.jobs")

DEDUPE_TTL = 3600
"""Seconds a dedupe key outlives the job's countdown, in case the job is lost."""

# Keys in Session.info: the jobs waiting for a commit, and whether the session's
# listeners are in place (added once per session, left until it is gone).
_PENDING = "app.jobs.pending"
_LISTENING = "app.jobs.listening"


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
      is cleared when the job starts.
    - `session`: send the job only after this session's next commit, and not at all
      if it rolls back. Pass it whenever the job reads what the caller is writing.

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
    if not sync_session.info.get(_LISTENING):
        event.listen(sync_session, "after_commit", _after_commit)
        event.listen(sync_session, "after_soft_rollback", _after_soft_rollback)
        sync_session.info[_LISTENING] = True
    sync_session.info.setdefault(_PENDING, []).append(pending)


def _after_commit(session: Session) -> None:
    for pending in session.info.pop(_PENDING, []):
        try:
            _send(pending)
        except Exception:
            # The data is committed; failing the request now would only mislead.
            # Features whose jobs must run also have a periodic sweep that finds
            # work left undone.
            logger.exception("Could not queue job %s after commit", pending.task.name)


def _after_soft_rollback(session: Session, previous_transaction: SessionTransaction) -> None:
    # Only the outermost transaction: rolling back a savepoint keeps the jobs.
    if previous_transaction.parent is None:
        session.info.pop(_PENDING, None)


def _send(pending: _Pending) -> None:
    options: dict[str, Any] = {}
    if pending.countdown is not None:
        options["countdown"] = pending.countdown
    if pending.dedupe_key is not None:
        key = broker.dedupe_key(pending.task.name, pending.dedupe_key)
        if not broker.claim(key, int(pending.countdown or 0) + DEDUPE_TTL):
            logger.debug("Job %s already queued for %r", pending.task.name, pending.dedupe_key)
            return
        options["headers"] = {"dedupe_key": key}
    pending.task.apply_async(pending.args, **options)
