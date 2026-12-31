"""Filter, sort and page the selected municipality's photo grid in PostgreSQL."""

import math

from fastapi import Request
from fastapi.responses import HTMLResponse
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.photo_form import license_options
from app.admin.shell import MunicipalityChoice
from app.auth.authorization import scope_to_user
from app.i18n import N_, gettext
from app.models.photo import (
    GeographicLocation,
    ImageAsset,
    ImageKind,
    PermissionBasis,
    PermissionScope,
    Photograph,
    PhotoMove,
    PhotoStatus,
    UsePermission,
)
from app.models.user import User
from app.rights import CreativeCommons
from app.storage import PRIVATE_DEFAULT
from app.templating import templates

PAGE_SIZE = 25
# Match str.strip() in publication_problems regardless of the database locale.
STRIP_CHARS = (
    " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
DEFAULT_STATUSES = (PhotoStatus.DRAFT, PhotoStatus.PUBLISHED, PhotoStatus.UNPUBLISHED)
STATUSES = {
    PhotoStatus.DRAFT: N_("Draft"),
    PhotoStatus.PUBLISHED: N_("Published"),
    PhotoStatus.UNPUBLISHED: N_("Unpublished"),
    PhotoStatus.ARCHIVED: N_("Archived"),
    PhotoStatus.HIDDEN_BY_CLAIM: N_("Hidden by a copyright claim"),
}
SORTS = {
    "created": Photograph.created_at,
    "title": func.lower(Photograph.title),
    "date": Photograph.date_start,
    "status": Photograph.status,
    "located": GeographicLocation.subject.is_not(None),
    "ar_ready": GeographicLocation.ar_ready,
}


def _has_image(condition: ColumnElement[bool]) -> ColumnElement[bool]:
    return (
        select(ImageAsset.id).where(ImageAsset.photograph_id == Photograph.id, condition).exists()
    )


def _requirements() -> dict[str, tuple[str, ColumnElement[bool]]]:
    """Filter on recorded requirements. Only publication checks private storage."""
    grant = UsePermission.basis == PermissionBasis.PERMISSION_GRANTED
    colorized = ImageAsset.kind == ImageKind.COLORIZED
    restored = ImageAsset.kind == ImageKind.RESTORED
    reviewed = (
        select(User.id)
        .where(
            User.id == ImageAsset.checked_against_original_by,
            User.display_name.op("~")(r"\S"),
        )
        .exists()
    )
    # Same rules as derivatives_allowed. The database requires a license
    # exactly when the rights status is Creative Commons.
    allowed = (
        UsePermission.scope.is_distinct_from(PermissionScope.DISPLAY_ONLY)
        & (
            Photograph.license.is_(None)
            | Photograph.license.in_(
                [license for license in CreativeCommons if license.allows_adaptations]
            )
        )
        & (
            UsePermission.basis.in_(
                [PermissionBasis.PUBLIC_DOMAIN, PermissionBasis.OWNED_BY_MUNICIPALITY]
            )
            | (grant & (UsePermission.scope == PermissionScope.DISPLAY_AND_DERIVATIVES))
            | (
                (UsePermission.basis == PermissionBasis.OPEN_LICENSE)
                & Photograph.license.is_not(None)
            )
        )
    )
    return {
        "source": (N_("Source"), Photograph.archival_source_id.is_(None)),
        "rights": (N_("Rights status"), Photograph.rights_status.is_(None)),
        "permission": (
            N_("Permission"),
            UsePermission.basis.is_(None)
            | (
                grant
                & (
                    UsePermission.granted_on.is_(None)
                    | func.coalesce(UsePermission.granted_by, "").op("!~")(r"\S")
                )
            ),
        ),
        "sharing": (
            N_("Sharing confirmation"),
            Photograph.sharing_confirmed_by.is_(None) | Photograph.sharing_confirmed_at.is_(None),
        ),
        "alt_text": (N_("Alt text"), func.coalesce(Photograph.alt_text, "").op("!~")(r"\S")),
        "subject": (N_("Subject location"), GeographicLocation.subject.is_(None)),
        "original": (N_("Original image"), ~_has_image(ImageAsset.kind == ImageKind.ORIGINAL)),
        "move": (
            N_("File transfer"),
            select(PhotoMove.photograph_id)
            .where(PhotoMove.photograph_id == Photograph.id)
            .exists(),
        ),
        "present_day": (
            N_("Present-day photo details"),
            _has_image(
                (ImageAsset.kind == ImageKind.PRESENT_DAY)
                & (
                    ImageAsset.capture_date.is_(None)
                    | (func.btrim(func.coalesce(ImageAsset.credit, ""), STRIP_CHARS) == "")
                    | ImageAsset.rights_status.is_(None)
                    | ImageAsset.sharing_confirmed_by.is_(None)
                    | ImageAsset.sharing_confirmed_at.is_(None)
                )
            ),
        ),
        "derivatives": (
            N_("Permission for alterations"),
            _has_image(restored | colorized) & allowed.is_not(True),
        ),
        "version_license": (
            N_("Project version license"),
            _has_image(~ImageAsset.license_allows_publication()),
        ),
        "label": (
            N_("Colorization label"),
            _has_image(colorized & ImageAsset.is_ai_generated.is_(None)),
        ),
        "review": (
            N_("Image review"),
            _has_image(
                (colorized | (restored & ImageAsset.is_ai_generated.is_(True)))
                & (ImageAsset.checked_against_original_at.is_(None) | ~reviewed)
            ),
        ),
    }


async def page(request: Request, db: AsyncSession, user: User) -> HTMLResponse:
    _ = gettext(request)
    town: MunicipalityChoice | None = request.state.municipality_choice
    if not town:
        return templates.TemplateResponse(
            request, "admin/photos.html", {"town": None}, headers={"Cache-Control": PRIVATE_DEFAULT}
        )

    params = request.query_params
    requirements = _requirements()
    statuses = {status: _(label) for status, label in STATUSES.items()}
    requested = set(params.getlist("status"))
    selected = tuple(status for status in statuses if status in requested) or DEFAULT_STATUSES
    missing = {key: _(label) for key, (label, _check) in requirements.items()}
    options = {
        "located": {"yes": _("Located"), "no": _("Unlocated")},
        "colorized": {"yes": _("Yes"), "no": _("No")},
        "license": license_options(request),
        "missing": {"any": _("Any missing requirement"), **missing},
    }
    filters = {key: params[key] for key, choices in options.items() if params.get(key) in choices}
    query = (
        select(
            Photograph.id,
            Photograph.title,
            Photograph.status,
            _has_image(ImageAsset.kind == ImageKind.ORIGINAL).label("original"),
        )
        .outerjoin(GeographicLocation)
        .outerjoin(Photograph.use_permission)
    )
    query = scope_to_user(query, user, Photograph.municipality_id).where(
        Photograph.municipality_id == town.id
    )
    if search := params.get("q", "").replace("\x00", "").strip():
        filters["q"] = search
        query = query.where(
            or_(
                Photograph.title.icontains(search, autoescape=True),
                Photograph.historical_address.icontains(search, autoescape=True),
                Photograph.current_address.icontains(search, autoescape=True),
            )
        )
    applied: dict[str, str | tuple[PhotoStatus, ...]] = dict(filters)
    if selected != DEFAULT_STATUSES:
        applied["status"] = selected
    if len(selected) < len(statuses):
        query = query.where(Photograph.status.in_(selected))
    located = GeographicLocation.subject.is_not(None)
    if "located" in filters:
        query = query.where(located if filters["located"] == "yes" else ~located)
    if "colorized" in filters:
        colorized = _has_image(ImageAsset.kind == ImageKind.COLORIZED)
        query = query.where(colorized if filters["colorized"] == "yes" else ~colorized)
    if "license" in filters:
        query = query.where(Photograph.license == filters["license"])
    if key := filters.get("missing"):
        checks = [condition for _, condition in requirements.values()]
        query = query.where(or_(*checks) if key == "any" else requirements[key][1])

    total = await db.scalar(query.with_only_columns(func.count(), maintain_column_froms=True)) or 0
    pages = max(1, math.ceil(total / PAGE_SIZE))
    try:
        number = max(1, min(int(params.get("page", "1")), pages))
    except ValueError:
        number = 1
    sort = params.get("sort", "created")
    if sort not in SORTS:
        sort = "created"
    direction = params.get("dir")
    if direction not in ("asc", "desc"):
        direction = "desc" if sort == "created" else "asc"
    column = SORTS[sort]
    order = column.asc() if direction == "asc" else column.desc()
    results = await db.execute(
        query.order_by(order.nulls_last(), Photograph.id)
        .offset((number - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    )
    return templates.TemplateResponse(
        request,
        "admin/photos.html",
        {
            "town": town,
            "photos": results.all(),
            "total": total,
            "page": number,
            "pages": pages,
            "options": options,
            "statuses": statuses,
            "selected": selected,
            "filters": applied,
            "paging": {**applied, "sort": sort, "dir": direction},
            "sort": sort,
            "direction": direction,
        },
        headers={"Cache-Control": PRIVATE_DEFAULT},
    )
