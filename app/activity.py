"""Writing the activity log (`app/models/activity.py`): one call per change.

    # A new thing: the entry keeps every field it was created with.
    await record_activity(db, ActivityAction.CREATED, photo, actor=user)

    # An edit: take a snapshot first; the entry keeps only the fields that changed.
    before = snapshot(photo)
    photo.title = title
    await record_activity(db, ActivityAction.UPDATED, photo, actor=user, before=before)

    # A deletion: call it before `db.delete`; the entry keeps every field.
    await record_activity(db, ActivityAction.DELETED, photo, actor=user)
    await db.delete(photo)

`record_activity` adds the entry to the caller's session and the caller commits, so
the entry is saved with the change it describes, or not at all. The municipality is
the entity's `municipality_id` (its own ID for a municipality) unless given. `actor`
is None for the system and the command line.

Snapshots are JSON (`to_json`): UUIDs, dates and decimals as strings, enums as their
values, geometry as `{"srid": ..., "wkb": "<hex>"}`. They leave out `created_at`,
`updated_at` and any field a model names in `__activity_exclude__` (a secret such as
`User.password_hash` must never reach the log).
"""

import datetime as dt
import decimal
import enum
import uuid
from collections.abc import Mapping
from typing import Any

from geoalchemy2 import WKBElement, WKTElement
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base, utc_now
from app.models.activity import ActivityAction, ActivityEntry
from app.models.user import User

ALWAYS_EXCLUDED = frozenset({"created_at", "updated_at"})
"""Fields no snapshot keeps: they change with every edit and say nothing about it."""

MUNICIPALITY_TABLE = "municipality"


def to_json(value: Any) -> Any:
    """`value` as something JSON can hold, keeping enough to put it back (M5.006).

    Raises `TypeError` for a type it does not know, so a model with a new kind of
    column fails its tests instead of writing a value that cannot be restored.
    """
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, enum.Enum):
        return to_json(value.value)
    if isinstance(value, uuid.UUID | decimal.Decimal):
        return str(value)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, WKBElement):
        return {"srid": value.srid, "wkb": value.desc}
    if isinstance(value, WKTElement):
        return {"srid": value.srid, "wkt": value.desc}
    if isinstance(value, Mapping):
        return {str(key): to_json(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_json(item) for item in value]
    raise TypeError(f"cannot record a {type(value).__name__} in the activity log")


def _excluded(entity: Base) -> frozenset[str]:
    own: frozenset[str] = frozenset(getattr(type(entity), "__activity_exclude__", ()))
    return ALWAYS_EXCLUDED | own


def snapshot(entity: Base) -> dict[str, Any]:
    """The entity's column values, by attribute name, as JSON.

    Fields not loaded (deferred, or expired by a flush that let the database fill
    them) are left out; `diff` compares only the fields both snapshots hold.
    """
    state = inspect(entity)
    excluded = _excluded(entity)
    return {
        attr.key: to_json(state.dict[attr.key])
        for attr in state.mapper.column_attrs
        if attr.key not in excluded and attr.key in state.dict
    }


def diff(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The fields whose values differ between two snapshots: (old values, new values).

    Only fields present in both are compared, so a field one snapshot could not
    load is not reported as changed.
    """
    changed = sorted(key for key in before.keys() & after.keys() if before[key] != after[key])
    return {key: before[key] for key in changed}, {key: after[key] for key in changed}


async def record_activity(
    db: AsyncSession,
    action: ActivityAction,
    entity: Base,
    *,
    actor: User | None,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    municipality_id: uuid.UUID | None = None,
) -> ActivityEntry | None:
    """Add an activity entry for `action` on `entity` to `db`; the caller commits.

    - `before`: a `snapshot(entity)` taken before the change. Given, the entry keeps
      only the fields that changed. Not given, it keeps no "before" (a new thing),
      except for `DELETED`, which keeps every field as it is now.
    - `after`: the state after the change; by default `snapshot(entity)` now, or
      nothing for `DELETED`.

    An `UPDATED` that changed nothing records nothing and returns None. A new
    entity is flushed first, so it has its ID and defaults before the snapshot.
    """
    state = inspect(entity)
    if state.transient:
        raise ValueError("add the entity to the session before recording its activity")
    if state.identity is None:
        await db.flush()
    identity = state.identity
    if identity is None or len(identity) != 1 or not isinstance(identity[0], uuid.UUID):
        raise ValueError("the activity log records entities with one UUID primary key")
    entity_id = identity[0]

    if action is ActivityAction.DELETED:
        before = snapshot(entity) if before is None else before
        after_state = after
    else:
        after_state = snapshot(entity) if after is None else after

    old: dict[str, Any] | None = dict(before) if before is not None else None
    new: dict[str, Any] | None = dict(after_state) if after_state is not None else None
    if old is not None and new is not None:
        old, new = diff(old, new)
        if action is ActivityAction.UPDATED and not new:
            return None

    entity_type: str = state.mapper.local_table.name  # type: ignore[attr-defined]
    if municipality_id is None:
        if entity_type == MUNICIPALITY_TABLE:
            municipality_id = entity_id
        else:
            municipality_id = getattr(entity, "municipality_id", None)

    entry = ActivityEntry(
        created_at=utc_now(),
        actor_id=actor.id if actor is not None else None,
        municipality_id=municipality_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=old,
        after=new,
    )
    db.add(entry)
    return entry
