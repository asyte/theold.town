"""Background jobs that failed for good (see `app/jobs/`).

A row is written when a job has used up its retries or failed with
`PermanentJobError`. The admin dashboard (M3.011) lists them; rows older than
`FAILED_JOB_RETENTION_DAYS` are removed by a daily job.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UUIDPrimaryKeyMixin, utc_now


class FailedJob(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "failed_job"

    task_name: Mapped[str] = mapped_column(String(200))
    task_id: Mapped[str] = mapped_column(String(64))
    # The job's arguments, or NULL for jobs declared with private_args=True.
    args: Mapped[list[Any] | None] = mapped_column(JSONB)
    kwargs: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer)
    error_type: Mapped[str] = mapped_column(String(200))
    error_message: Mapped[str] = mapped_column(Text)
    traceback: Mapped[str] = mapped_column(Text)
    failed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
