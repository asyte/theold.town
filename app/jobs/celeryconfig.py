"""Celery settings, read by Celery the first time it needs them (`runner.py`).

Settings that change between deployments come from `app.config` (`REDIS_URL`);
the rest is fixed here, in code. The periodic jobs (Celery beat) are listed at the
end.
"""

from celery.schedules import crontab

from app.config import get_settings
from app.jobs.runner import DEFAULT_TIME_LIMIT, HARD_LIMIT_GRACE, VISIBILITY_TIMEOUT

broker_url = get_settings().redis_url
broker_connection_retry_on_startup = True
broker_transport_options = {"visibility_timeout": VISIBILITY_TIMEOUT}

# JSON only: a pickled message could run code when read.
task_serializer = "json"
result_serializer = "json"
event_serializer = "json"
accept_content = ["json"]

# Jobs write their results to the database; Celery keeps none.
task_ignore_result = True
result_backend = None

# A job is acknowledged when it finishes, not when it starts, so a job whose
# worker dies is run again (jobs are idempotent). Each worker process takes one
# job at a time, so a long job holds up no others queued behind it.
task_acks_late = True
task_reject_on_worker_lost = True
worker_prefetch_multiplier = 1

task_soft_time_limit = DEFAULT_TIME_LIMIT
task_time_limit = DEFAULT_TIME_LIMIT + HARD_LIMIT_GRACE

timezone = "UTC"
enable_utc = True

# The worker logs through app.logs (runner.py), not Celery's own setup.
worker_hijack_root_logger = False

# --- Periodic jobs (Celery beat) ----------------------------------------------------
# Times are UTC. Add an entry here when a feature needs a job run on a schedule.

beat_schedule = {
    "purge-old-failed-jobs": {
        "task": "app.jobs.purge_old_failed_jobs",
        "schedule": crontab(hour=3, minute=30),
    },
    "purge-expired-sessions": {
        "task": "app.auth.purge_expired_sessions",
        "schedule": crontab(hour=3, minute=40),
    },
    "purge-old-security-events": {
        "task": "app.auth.purge_old_security_events",
        "schedule": crontab(hour=3, minute=50),
    },
    # A few times a year: the world overview map (app/tiles/basemap.py).
    "refresh-overview-map": {
        "task": "app.tiles.refresh_overview_map",
        "schedule": crontab(day_of_month=2, month_of_year="1,4,7,10", hour=4, minute=15),
    },
    "maintain-municipality-tiles": {
        "task": "app.tiles.maintain_municipality_tiles",
        "schedule": crontab(minute=5),
    },
    "refresh-osm-extract": {
        "task": "app.geocoding.refresh_osm_extract",
        "schedule": crontab(day_of_month=1, hour=6, minute=15),
    },
    "reconcile-web-images": {
        "task": "app.images.reconcile_web_images",
        "schedule": crontab(minute="*/5"),
    },
}
