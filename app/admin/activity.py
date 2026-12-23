"""The activity log pages: a filterable list (`GET /activity`) and one entry with its
changes (`GET /activity/{entry_id}`). Entries are written by `app/activity.py`.

The admin's alone for now (`require_admin`: 404 for anyone else). Both queries go
through `scope_to_user`, so opening the pages to representatives (M5.002) shows
them only their municipality's entries. The header selection further limits the
list, filter choices and individual entries to the active municipality.

Filters are plain query parameters, so a filtered page can be bookmarked or shared:
`municipality`, `actor` (a user ID, or `system` for entries with no user), `entity`
(an entity type such as `photo`), `action`, `from` and `to` (dates, `YYYY-MM-DD`,
both included, in UTC) and `page`. A value that cannot be read is reported next to
its field and not applied; the rest still are.
"""

import json
import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

from babel import Locale, UnknownLocaleError
from babel.dates import format_datetime
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.admin.nav import ADMIN_ONLY, NavItem, navigation
from app.admin.shell import current_municipality_id
from app.auth.authorization import require_admin, scope_to_user
from app.db import get_session
from app.hosts import SiteKind, site_route
from app.i18n import N_, current_language, gettext
from app.models.activity import ActivityAction, ActivityEntry
from app.models.municipality import Municipality
from app.models.user import User
from app.templating import templates

router = APIRouter(route_class=site_route(SiteKind.ADMIN))

ACTIVITY_PATH = "/activity"

# The admin's alone for now; M5.002 opens it to representatives.
navigation.register(NavItem("activity", N_("Activity log"), ACTIVITY_PATH, roles=ADMIN_ONLY))
PAGE_SIZE = 50
SYSTEM_ACTOR = "system"
"""The `actor` filter value for entries made by the system or the command line."""

ACTION_LABELS = {
    ActivityAction.CREATED: N_("Created"),
    ActivityAction.UPDATED: N_("Edited"),
    ActivityAction.UPLOADED: N_("Uploaded"),
    ActivityAction.PUBLISHED: N_("Published"),
    ActivityAction.UNPUBLISHED: N_("Unpublished"),
    ActivityAction.ARCHIVED: N_("Archived"),
    ActivityAction.DELETED: N_("Deleted"),
    ActivityAction.FLAG_DECIDED: N_("Flag decided"),
}


@dataclass
class Filters:
    """The filters read from the query string. `values` holds what was typed, to
    show in the form again; `errors` the fields that could not be read."""

    municipality_id: uuid.UUID | None = None
    actor_id: uuid.UUID | None = None
    system_actor: bool = False
    entity_type: str | None = None
    action: ActivityAction | None = None
    date_from: date | None = None
    date_to: date | None = None
    values: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    def apply[*Ts](self, statement: Select[*Ts]) -> Select[*Ts]:
        if self.municipality_id is not None:
            statement = statement.where(ActivityEntry.municipality_id == self.municipality_id)
        if self.system_actor:
            statement = statement.where(ActivityEntry.actor_id.is_(None))
        elif self.actor_id is not None:
            statement = statement.where(ActivityEntry.actor_id == self.actor_id)
        if self.entity_type is not None:
            statement = statement.where(ActivityEntry.entity_type == self.entity_type)
        if self.action is not None:
            statement = statement.where(ActivityEntry.action == self.action)
        if self.date_from is not None:
            start = datetime.combine(self.date_from, time.min, UTC)
            statement = statement.where(ActivityEntry.created_at >= start)
        if self.date_to is not None:
            end = datetime.combine(self.date_to, time.max, UTC)
            statement = statement.where(ActivityEntry.created_at <= end)
        return statement

    def params(self) -> dict[str, str]:
        """The query parameters of these filters, as typed, errors left out: the
        links to other pages keep them (`query_url` in the templates)."""
        return {
            key: value for key, value in self.values.items() if value and key not in self.errors
        }


def read_filters(request: Request, **raw: str) -> Filters:
    """Filters from the query parameters in `raw`; values that cannot be read become
    errors (in the page's language) and are not applied."""
    _ = gettext(request)
    filters = Filters(values={key: value.strip() for key, value in raw.items()})
    values = filters.values

    def as_uuid(key: str) -> uuid.UUID | None:
        try:
            return uuid.UUID(values[key]) if values[key] else None
        except ValueError:
            filters.errors[key] = _("Choose a value from the list.")
            return None

    def as_date(key: str) -> date | None:
        try:
            return date.fromisoformat(values[key]) if values[key] else None
        except ValueError:
            filters.errors[key] = _("Enter a date such as 2026-12-31.")
            return None

    filters.municipality_id = as_uuid("municipality")
    if values["actor"] == SYSTEM_ACTOR:
        filters.system_actor = True
    else:
        filters.actor_id = as_uuid("actor")
    filters.entity_type = values["entity"] or None
    if values["action"]:
        try:
            filters.action = ActivityAction(values["action"])
        except ValueError:
            filters.errors["action"] = _("Choose a value from the list.")
    filters.date_from = as_date("from")
    filters.date_to = as_date("to")
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        filters.errors["to"] = _("The end date is before the start date.")
        filters.date_to = None
    return filters


def _locale(request: Request) -> Locale:
    try:
        return Locale.parse(current_language(request), sep="-")
    except (ValueError, UnknownLocaleError):
        return Locale("en")


def _when(request: Request, moment: datetime) -> str:
    """The time of an entry, in UTC, in the page's language."""
    return format_datetime(moment, "medium", tzinfo=UTC, locale=_locale(request)) + " UTC"


def _action_label(request: Request, action: ActivityAction) -> str:
    return gettext(request)(ACTION_LABELS.get(action, action.value))


def _actor_label(request: Request, name: str | None) -> str:
    """The user's name; entries with no user (or whose account was deleted) were
    made by the system or the command line."""
    return name or gettext(request)("System or command line")


def show_value(value: Any) -> str | None:
    """A snapshot value as text: strings as they are, None as None (shown as empty),
    anything else as JSON."""
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _visible_entries(user: User, selected: uuid.UUID | None) -> Select[ActivityEntry]:
    statement = scope_to_user(select(ActivityEntry), user, ActivityEntry.municipality_id)
    if selected is not None:
        statement = statement.where(ActivityEntry.municipality_id == selected)
    return statement


async def _options(
    db: AsyncSession, entries: Select[ActivityEntry]
) -> tuple[list[tuple[uuid.UUID, str]], list[str]]:
    """Users and entity types in the current log, before applying form filters."""
    visible = entries.subquery()
    actors = await db.execute(
        select(User.id, User.display_name)
        .where(User.id.in_(select(visible.c.actor_id).where(visible.c.actor_id.is_not(None))))
        .order_by(User.display_name, User.id)
    )
    entity_types = await db.scalars(
        select(visible.c.entity_type).distinct().order_by(visible.c.entity_type)
    )
    return (
        [(row.id, row.display_name) for row in actors],
        list(entity_types),
    )


@router.get(ACTIVITY_PATH, response_class=HTMLResponse)
async def activity_list(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
    municipality: str = "",
    actor: str = "",
    entity: str = "",
    action: str = "",
    date_from: Annotated[str, Query(alias="from")] = "",
    date_to: Annotated[str, Query(alias="to")] = "",
    page: Annotated[int, Query(ge=1)] = 1,
) -> HTMLResponse:
    selected = current_municipality_id(request)
    visible = _visible_entries(user, selected)
    # A bookmarked municipality filter only applies in the site-wide log.
    filters = read_filters(
        request,
        municipality=municipality if selected is None else "",
        actor=actor,
        entity=entity,
        action=action,
        **{"from": date_from, "to": date_to},
    )
    scoped = filters.apply(visible)
    total = await db.scalar(select(func.count()).select_from(scoped.subquery())) or 0
    pages = max(1, math.ceil(total / PAGE_SIZE))
    page = min(page, pages)

    rows = await db.execute(
        scoped.add_columns(User.display_name)
        .outerjoin(User, User.id == ActivityEntry.actor_id)
        .order_by(ActivityEntry.created_at.desc(), ActivityEntry.id.desc())
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    )
    entries = [
        {
            "id": entry.id,
            "when": _when(request, entry.created_at),
            "when_iso": entry.created_at.isoformat(),
            "actor": _actor_label(request, name),
            "action": _action_label(request, entry.action),
            "entity_type": entry.entity_type,
            "entity_id": entry.entity_id,
            "municipality_id": entry.municipality_id,
            "fields": sorted((entry.before or {}).keys() | (entry.after or {}).keys()),
        }
        for entry, name in rows
    ]
    municipality_options = None
    if selected is None:
        municipality_ids = set(
            await db.scalars(visible.with_only_columns(ActivityEntry.municipality_id).distinct())
        )
        municipality_options = [
            (str(t.id), t.label) for t in request.state.municipalities if t.id in municipality_ids
        ]
    actors, entity_types = await _options(db, visible)
    _ = gettext(request)
    return templates.TemplateResponse(
        request,
        "admin/activity.html",
        {
            "entries": entries,
            "filters": filters,
            "values": filters.values,
            "errors": filters.errors,
            "municipality_options": municipality_options,
            "actor_options": [(str(actor_id), name) for actor_id, name in actors],
            "entity_options": [(found, found) for found in entity_types],
            "actions": [(found.value, _action_label(request, found)) for found in ActivityAction],
            "system_actor": SYSTEM_ACTOR,
            "total": total,
            "page": page,
            "pages": pages,
        },
        status_code=400 if filters.errors else 200,
        headers={"Cache-Control": "no-store"},
    )


@router.get(ACTIVITY_PATH + "/{entry_id}", response_class=HTMLResponse)
async def activity_detail(
    request: Request,
    entry_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(require_admin)],
) -> HTMLResponse:
    statement = (
        _visible_entries(user, current_municipality_id(request))
        .add_columns(User.display_name)
        .outerjoin(User, User.id == ActivityEntry.actor_id)
        .where(ActivityEntry.id == entry_id)
    )
    found = (await db.execute(statement)).first()
    if found is None:
        raise HTTPException(status_code=404)
    entry, name = found
    municipality_name = None
    if entry.municipality_id is not None:
        municipality_name = await db.scalar(
            select(Municipality.name).where(Municipality.id == entry.municipality_id)
        )
    before, after = entry.before, entry.after
    changes = [
        {
            "field": key,
            "before": show_value((before or {}).get(key)),
            "after": show_value((after or {}).get(key)),
        }
        for key in sorted((before or {}).keys() | (after or {}).keys())
    ]
    return templates.TemplateResponse(
        request,
        "admin/activity_entry.html",
        {
            "municipality_return_url": ACTIVITY_PATH,
            "entry": entry,
            "when": _when(request, entry.created_at),
            "actor": _actor_label(request, name),
            "action": _action_label(request, entry.action),
            "municipality_name": municipality_name,
            "changes": changes,
            "has_before": before is not None,
            "has_after": after is not None,
        },
        headers={"Cache-Control": "no-store"},
    )
