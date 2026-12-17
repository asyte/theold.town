"""Redis keys the job runner keeps beside Celery's queue.

- Dedupe keys (`enqueue(..., dedupe_key=...)`): set with `SET NX` before sending,
  cleared if the send fails or when the job starts. Each send owns its claim
  so a late delivery cannot clear a later job's key.
- Start counters: how many times a job has started, retries and redeliveries
  included, so a job that kills its worker every time stops being redelivered.

Redis is reached with the same `REDIS_URL` as the Celery broker. The calls are
synchronous, like Celery's own sending; they are short. Those made as a job starts
or ends are best effort: a Redis hiccup is logged and the job goes on.
"""

import logging
from uuid import uuid4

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


def claim(key: str, ttl: int) -> str | None:
    """Return the token for this send, or None if a job is already queued."""
    token = uuid4().hex
    return token if redis_client().set(key, token, nx=True, ex=ttl) else None


_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


def release(key: str, token: str) -> None:
    """Atomically delete the key only if this send still owns it (best effort)."""
    try:
        redis_client().eval(_RELEASE, 1, key, token)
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
