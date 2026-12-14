"""Redis keys the job runner keeps beside Celery's queue.

- Dedupe keys (`enqueue(..., dedupe_key=...)`): set with `SET NX` when a job is
  queued, deleted when it starts, so a second request for the same work while the
  first is still waiting is dropped.
- Start counters: how many times a job has started, retries and redeliveries
  included, so a job that kills its worker every time stops being redelivered.

Redis is reached with the same `REDIS_URL` as the Celery broker. The calls are
synchronous, like Celery's own sending; they are short. Those made as a job starts
or ends are best effort: a Redis hiccup is logged and the job goes on.
"""

import logging

import redis

from app.config import get_settings

logger = logging.getLogger("app.jobs")

KEY_PREFIX = "theoldtown:jobs:"
STARTS_TTL = 2 * 24 * 3600
"""Start counters expire after two days, well past a job's last retry."""

_clients: dict[str, redis.Redis] = {}


def redis_client() -> redis.Redis:
    """A client for `REDIS_URL`, made on first use and kept (it pools connections)."""
    url = get_settings().redis_url
    client = _clients.get(url)
    if client is None:
        client = redis.Redis.from_url(url)
        _clients[url] = client
    return client


def dedupe_key(task_name: str, key: str) -> str:
    return f"{KEY_PREFIX}dedupe:{task_name}:{key}"


def claim(key: str, ttl: int) -> bool:
    """Set `key` if it is not set yet; whether this call set it."""
    return bool(redis_client().set(key, "1", nx=True, ex=ttl))


def release(key: str) -> None:
    """Delete a dedupe key (best effort)."""
    try:
        redis_client().delete(key)
    except redis.RedisError:
        logger.warning("Could not clear dedupe key %s", key, exc_info=True)


def count_start(task_id: str) -> int | None:
    """Record that the job `task_id` is starting; how many times it has started, or
    `None` if Redis could not say (best effort)."""
    key = f"{KEY_PREFIX}starts:{task_id}"
    try:
        pipe = redis_client().pipeline()
        pipe.incr(key)
        pipe.expire(key, STARTS_TTL)
        starts, _ = pipe.execute()
    except redis.RedisError:
        logger.warning("Could not count the starts of job %s", task_id, exc_info=True)
        return None
    return int(starts)


def forget_starts(task_id: str) -> None:
    """Delete a job's start counter once it has finished (best effort)."""
    try:
        redis_client().delete(f"{KEY_PREFIX}starts:{task_id}")
    except redis.RedisError:
        logger.warning("Could not clear the start count of job %s", task_id, exc_info=True)
