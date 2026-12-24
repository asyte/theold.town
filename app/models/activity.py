"""The activity log: who changed what in the content, and when (`app/activity.py`).

One row per change: uploads, edits, publishing and unpublishing, archiving,
deleting, flag decisions. The admin browses it at `/activity`
(`app/admin/activity.py`); representatives' changes can be undone from it in
phase 3 (M5.006), so each entry keeps the values it changed.

This is a content audit log. Sign-ins and account changes are security events
(`app/models/security_event.py`), kept apart and deleted after 90 days; activity
entries are kept.

- `actor_id`: who made the change. NULL for the system (a job, an automatic
  copyright removal) and the command line. Set to NULL if the account is deleted
  (the entry then shows as the system's); accounts are normally deactivated, not
  deleted, so their entries keep their name.
- `municipality_id`: the municipality the changed thing belongs to, so the log can
  be scoped like everything else (`scope_to_user`). NULL for changes that belong
  to none. Municipalities are archived, not deleted: the foreign key has no
  `ON DELETE`, so deleting one that has entries is refused.
- `entity_type`, `entity_id`: what changed: the model's table name (`photo`) and
  its ID. No foreign key: the entry outlives a deleted row.
- `before`, `after`: the changed fields only, as JSON (`app.activity.snapshot`),
  before and after the change. NULL when there is no "before" (created) or no
  "after" (deleted).
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UUIDPrimaryKeyMixin, utc_now

ENTITY_TYPE_MAX_LENGTH = 50


class ActivityAction(enum.StrEnum):
    """What was done. A new action needs a migration that widens the check
    constraint, as `34d5195103fe` does for security events."""

    CREATED = "created"
    UPDATED = "updated"
    UPLOADED = "uploaded"
    PUBLISHED = "published"
    UNPUBLISHED = "unpublished"
    ARCHIVED = "archived"
    DELETED = "deleted"
    FLAG_DECIDED = "flag_decided"


def _values(kind: type[enum.StrEnum]) -> list[str]:
    return [member.value for member in kind]


def _in(column: str, kind: type[enum.StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in _values(kind))})"


class ActivityEntry(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "activity_entry"
    __table_args__ = (
        CheckConstraint(_in("action", ActivityAction), name="action"),
        CheckConstraint("length(entity_type) > 0", name="entity_type_not_empty"),
        # What the log page and M5.006 ask: one municipality's entries, newest
        # first, and the history of one thing.
        Index("ix_activity_entry_municipality_id_created_at", "municipality_id", "created_at"),
        Index("ix_activity_entry_entity_type_entity_id", "entity_type", "entity_id"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), index=True
    )
    municipality_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("municipality.id"))
    action: Mapped[ActivityAction] = mapped_column(
        Enum(
            ActivityAction,
            native_enum=False,
            create_constraint=False,  # the named check constraint above
            length=30,
            values_callable=_values,
        )
    )
    entity_type: Mapped[str] = mapped_column(String(ENTITY_TYPE_MAX_LENGTH))
    entity_id: Mapped[uuid.UUID]
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))

    def __repr__(self) -> str:
        return f"<ActivityEntry {self.action} {self.entity_type} {self.entity_id}>"
