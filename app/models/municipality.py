"""Municipalities: the unit of everything on the site.

Each one has its own subdomain (`{subdomain}.theold.town`), storage namespace,
languages, plan, map view and tile areas (docs/design.md, Admin panel:
Municipalities). Municipalities are archived, never deleted: the activity log and
representatives point at them with foreign keys that refuse a delete.

- `subdomain`: a DNS label, lowercase, 3 to 63 characters, not a reserved name
  (`check_subdomain`). It can be renamed: a published municipality's old subdomain
  then redirects to the new one for a while (`SubdomainRedirect`).
- `storage_key`: the municipality's storage namespace (`app/storage/keys.py`). Set
  from the subdomain when the municipality is created and never changed after, so
  renaming the subdomain moves no files. A trigger refuses any change in the
  database too. Use `free_storage_key` to pick one: a renamed municipality keeps its
  old key, so a new one taking that subdomain needs another.
- `languages`, `default_language`: the public site's languages, as codes from
  `app/i18n/languages.toml` (`fr-CA`); the default is one of them. Which languages
  may be offered (complete catalogs only) is the form's check (M1.023).
- `plan`, `plan_override`: a free municipality with the override has every paid
  feature (`has_paid_features`). Stored only until billing (M5.016).
- `status`: `draft` (invisible to the public), `published`, `archived`;
  `published_at` and `archived_at` say when it last became so.
- `default_center`, `default_zoom`: the map's opening view, both set or neither
  (none until the map settings page or the place lookup sets it, M1.026, M1.037).
- `tile_areas`: where tiles are generated (M1.027). `tiles_status` follows the job;
  `tiles_path`, `tiles_build_day` and `tiles_generated_at` describe the active map.
  `tiles_rebuilding` remembers a pending area build through failures and restarts.
- `boundary`: the official outline, when it was found as the municipality was
  created (M1.037), from `boundary_source`; `census_geoid` is the US Census place it
  was picked from (`app/models/place.py`). The outline seeds the first tile area and
  the default view; it is not shown on public maps.
"""

import enum
import re
import uuid
from collections.abc import Collection, Iterable
from datetime import date, datetime
from typing import Any, NamedTuple

from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    SmallInteger,
    String,
    Text,
    delete,
    false,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db import SRID, Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now
from app.storage.keys import WINDOWS_DEVICE_NAMES

NAME_MAX_LENGTH = 100
REGION_MAX_LENGTH = 100
SUBDOMAIN_MIN_LENGTH = 3
SUBDOMAIN_MAX_LENGTH = 63
LANGUAGE_MAX_LENGTH = 35
MIN_ZOOM = 0
MAX_ZOOM = 22

RESERVED_SUBDOMAINS = frozenset(
    {
        # The site's own hosts and the usual service names.
        "admin",
        "www",
        "api",
        "app",
        "mail",
        "email",
        "smtp",
        "imap",
        "pop",
        "mx",
        "ftp",
        "static",
        "assets",
        "media",
        "img",
        "images",
        "cdn",
        "tiles",
        "maps",
        "status",
        "docs",
        "help",
        "support",
        "blog",
        "news",
        "dev",
        "test",
        "staging",
        "demo",
        "beta",
        "preview",
        "ns1",
        "ns2",
        "dns",
        "auth",
        "login",
        "account",
        "accounts",
        "dashboard",
        "about",
        "contact",
        "legal",
        "privacy",
        "terms",
        "security",
        "abuse",
        "postmaster",
        "webmaster",
        "hostmaster",
        "root",
        "localhost",
    }
)
"""Subdomains no municipality may take. `ADMIN_SUBDOMAIN`, if set to something
else, is refused by the form as well (M1.023)."""

# Lowercase letters, digits and hyphens; no hyphen first or last. Length is
# checked apart, for a clearer message.
_SUBDOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")
_SUBDOMAIN_SQL = "^[a-z0-9]([a-z0-9-]*[a-z0-9])?$"
# A language tag as `languages.toml` writes them: `es`, `fr-CA`, `zh-Hant`.
_LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")

# Babel's territories include codes that are not ISO 3166-1 alpha-2 country codes:
# regions (EU, UN), reserved and private-use codes.
_NOT_COUNTRIES = frozenset(
    {"AC", "CP", "CQ", "DG", "EA", "EU", "EZ", "IC", "QO", "TA", "UN", "XA", "XB", "XK", "ZZ"}
)


def _countries() -> frozenset[str]:
    from babel import Locale

    territories = Locale("en").territories
    return frozenset(
        code
        for code in territories
        if isinstance(code, str)
        and len(code) == 2
        and code.isalpha()
        and code not in _NOT_COUNTRIES
    )


COUNTRIES = _countries()
"""ISO 3166-1 alpha-2 country codes (from Babel's CLDR data)."""


class InvalidMunicipalityError(ValueError):
    """A value a municipality cannot hold. The message says why, in English; the
    form (M1.023) shows its own translated messages."""


def check_subdomain(value: str) -> str:
    """`value` as a subdomain (lowercased, spaces trimmed), or
    `InvalidMunicipalityError` if it cannot be one."""
    subdomain = value.strip().lower()
    if not SUBDOMAIN_MIN_LENGTH <= len(subdomain) <= SUBDOMAIN_MAX_LENGTH:
        raise InvalidMunicipalityError(
            f"a subdomain has {SUBDOMAIN_MIN_LENGTH} to {SUBDOMAIN_MAX_LENGTH} characters"
        )
    if not subdomain.isascii() or not _SUBDOMAIN.fullmatch(subdomain):
        raise InvalidMunicipalityError(
            "a subdomain has only letters, digits and hyphens, and no hyphen first or last"
        )
    if subdomain in RESERVED_SUBDOMAINS:
        raise InvalidMunicipalityError(f"{subdomain!r} is reserved")
    return subdomain


def check_country(value: str) -> str:
    """`value` as an ISO 3166-1 alpha-2 code (uppercased), or
    `InvalidMunicipalityError`."""
    code = value.strip().upper()
    if code not in COUNTRIES:
        raise InvalidMunicipalityError(f"{value!r} is not an ISO 3166-1 country code")
    return code


def check_languages(values: Iterable[str]) -> list[str]:
    """`values` as a list of language tags, in order, without repeats; at least one."""
    codes: list[str] = []
    for value in values:
        if not _LANGUAGE.fullmatch(value) or len(value) > LANGUAGE_MAX_LENGTH:
            raise InvalidMunicipalityError(f"{value!r} is not a language tag")
        if value not in codes:
            codes.append(value)
    if not codes:
        raise InvalidMunicipalityError("a municipality needs at least one language")
    return codes


class MunicipalityPlan(enum.StrEnum):
    FREE = "free"
    PAID = "paid"


class MunicipalityStatus(enum.StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class BoundarySource(enum.StrEnum):
    """Where a municipality's outline came from (`app/places/outlines.py`)."""

    TIGERWEB = "tigerweb"  # the US Census
    NOMINATIM = "nominatim"  # OpenStreetMap


class TilesStatus(enum.StrEnum):
    """The tile generation job's progress (M1.027)."""

    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


def _values(kind: type[enum.StrEnum]) -> list[str]:
    return [member.value for member in kind]


def _in(column: str, kind: type[enum.StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in _values(kind))})"


def _enum(kind: type[enum.StrEnum]) -> Enum:
    return Enum(
        kind,
        native_enum=False,
        create_constraint=False,  # the named check constraints below
        length=20,
        values_callable=_values,
    )


class Municipality(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "municipality"
    __activity_exclude__ = ("tiles_started_at", "tiles_rebuilding")
    __table_args__ = (
        CheckConstraint(_in("plan", MunicipalityPlan), name="plan"),
        CheckConstraint(_in("status", MunicipalityStatus), name="status"),
        CheckConstraint(_in("tiles_status", TilesStatus), name="tiles_status"),
        CheckConstraint(_in("boundary_source", BoundarySource), name="boundary_source"),
        CheckConstraint(
            "(boundary IS NULL) = (boundary_source IS NULL)", name="boundary_source_set"
        ),
        CheckConstraint("census_geoid ~ '^[0-9]{7,10}$'", name="census_geoid_format"),
        CheckConstraint("length(name) > 0", name="name_not_empty"),
        CheckConstraint(
            f"subdomain ~ '{_SUBDOMAIN_SQL}' AND length(subdomain) BETWEEN"
            f" {SUBDOMAIN_MIN_LENGTH} AND {SUBDOMAIN_MAX_LENGTH}",
            name="subdomain_format",
        ),
        CheckConstraint(
            f"storage_key ~ '{_SUBDOMAIN_SQL}' AND length(storage_key) BETWEEN"
            f" {SUBDOMAIN_MIN_LENGTH} AND {SUBDOMAIN_MAX_LENGTH}",
            name="storage_key_format",
        ),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country_format"),
        # Also means at least one language.
        CheckConstraint("default_language = ANY (languages)", name="default_language_listed"),
        CheckConstraint(
            "(default_center IS NULL) = (default_zoom IS NULL)", name="default_view_complete"
        ),
        CheckConstraint(
            f"default_zoom BETWEEN {MIN_ZOOM} AND {MAX_ZOOM}", name="default_zoom_range"
        ),
        CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL", name="published_at_set"
        ),
        CheckConstraint("status <> 'archived' OR archived_at IS NOT NULL", name="archived_at_set"),
    )

    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH))
    state_or_region: Mapped[str] = mapped_column(
        String(REGION_MAX_LENGTH), default="", server_default=""
    )
    country: Mapped[str] = mapped_column(String(2))
    subdomain: Mapped[str] = mapped_column(String(SUBDOMAIN_MAX_LENGTH), unique=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Add this side of the municipality/photograph cycle after both tables exist.
    cover_photo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("photograph.id", ondelete="SET NULL", use_alter=True)
    )
    languages: Mapped[list[str]] = mapped_column(ARRAY(String(LANGUAGE_MAX_LENGTH)))
    default_language: Mapped[str] = mapped_column(String(LANGUAGE_MAX_LENGTH))
    plan: Mapped[MunicipalityPlan] = mapped_column(
        _enum(MunicipalityPlan), default=MunicipalityPlan.FREE, server_default="free"
    )
    plan_override: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    status: Mapped[MunicipalityStatus] = mapped_column(
        _enum(MunicipalityStatus), default=MunicipalityStatus.DRAFT, server_default="draft"
    )
    default_center: Mapped[WKBElement | None] = mapped_column(Geometry("POINT", srid=SRID))
    default_zoom: Mapped[int | None] = mapped_column(SmallInteger)
    tile_areas: Mapped[WKBElement | None] = mapped_column(Geometry("MULTIPOLYGON", srid=SRID))
    tiles_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tiles_status: Mapped[TilesStatus | None] = mapped_column(_enum(TilesStatus))
    tiles_path: Mapped[str | None] = mapped_column(String(96))
    tiles_build_day: Mapped[date | None] = mapped_column(Date)
    tiles_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tiles_rebuilding: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    boundary: Mapped[WKBElement | None] = mapped_column(Geometry("MULTIPOLYGON", srid=SRID))
    boundary_source: Mapped[BoundarySource | None] = mapped_column(_enum(BoundarySource))
    census_geoid: Mapped[str | None] = mapped_column(String(10))
    storage_key: Mapped[str] = mapped_column(String(SUBDOMAIN_MAX_LENGTH), unique=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __init__(self, **kwargs: Any) -> None:
        storage_key = kwargs.pop("storage_key", None)
        super().__init__(**kwargs)
        if storage_key is None and self.subdomain is not None:
            storage_key = _pick_storage_key(self.subdomain)
        if storage_key is not None:
            self.storage_key = storage_key

    @validates("subdomain")
    def _check_subdomain(self, _key: str, value: str) -> str:
        return check_subdomain(value)

    @validates("storage_key")
    def _check_storage_key(self, _key: str, value: str) -> str:
        current = self.__dict__.get("storage_key")
        if current is not None and value != current:
            raise InvalidMunicipalityError("a municipality's storage key never changes")
        # Same rules as a subdomain, reserved names aside: a renamed municipality
        # keeps its key even if that name is reserved later.
        if not (
            SUBDOMAIN_MIN_LENGTH <= len(value) <= SUBDOMAIN_MAX_LENGTH
            and _SUBDOMAIN.fullmatch(value)
            and value not in WINDOWS_DEVICE_NAMES
        ):
            raise InvalidMunicipalityError(f"{value!r} is not a storage key")
        return value

    @validates("country")
    def _check_country(self, _key: str, value: str) -> str:
        return check_country(value)

    @validates("languages")
    def _check_languages(self, _key: str, value: list[str]) -> list[str]:
        return check_languages(value)

    @property
    def has_paid_features(self) -> bool:
        """Whether the paid features are on: a paid plan, or the admin's override."""
        return self.plan is MunicipalityPlan.PAID or self.plan_override

    def __repr__(self) -> str:
        return f"<Municipality {self.id} {self.subdomain}>"


def _pick_storage_key(base: str, taken: Collection[str] = ()) -> str:
    """Use the checked subdomain, adding -2, -3, ... for device names or keys in use."""
    candidate, number = base, 1
    while candidate in WINDOWS_DEVICE_NAMES or candidate in taken:
        number += 1
        suffix = f"-{number}"
        candidate = base[: SUBDOMAIN_MAX_LENGTH - len(suffix)].rstrip("-") + suffix
    return candidate


async def free_storage_key(db: AsyncSession, subdomain: str) -> str:
    """Pick a portable key, skipping keys still held by renamed municipalities."""
    base = check_subdomain(subdomain)
    # A suffix can replace both the end of a long name and any hyphens
    # immediately before the cut (see _pick_storage_key).
    prefix = base[: SUBDOMAIN_MAX_LENGTH - 10].rstrip("-")
    taken = set(
        await db.scalars(
            select(Municipality.storage_key).where(
                Municipality.storage_key.startswith(prefix, autoescape=True)
            )
        )
    )
    return _pick_storage_key(base, taken)


class MunicipalityTileFile(Base):
    """An inactive archive held for open maps or awaiting the first upload."""

    __tablename__ = "municipality_tile_file"

    municipality_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("municipality.id"), primary_key=True
    )
    path: Mapped[str] = mapped_column(String(96), primary_key=True)
    delete_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SubdomainRedirect(UUIDPrimaryKeyMixin, Base):
    """An old subdomain of a renamed municipality, redirected (301) to its current
    one until `expires_at` (`SUBDOMAIN_REDIRECT_DAYS` after the rename), so links to
    the old address keep working. Kept only for municipalities that were published:
    a draft has no public links.

    A municipality that takes the subdomain (the same one renamed back, or another)
    ends the redirect (`release_subdomain`). Expired rows are ignored, and deleted
    by the next rename.
    """

    __tablename__ = "subdomain_redirect"

    subdomain: Mapped[str] = mapped_column(String(SUBDOMAIN_MAX_LENGTH), unique=True)
    municipality_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("municipality.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"<SubdomainRedirect {self.subdomain} -> {self.municipality_id}>"


async def release_subdomain(db: AsyncSession, subdomain: str) -> None:
    """End any redirect from `subdomain`, because a municipality is taking it."""
    await db.execute(delete(SubdomainRedirect).where(SubdomainRedirect.subdomain == subdomain))


async def keep_old_subdomain(
    db: AsyncSession, municipality: Municipality, old: str, until: datetime
) -> None:
    """Redirect `old`, the subdomain `municipality` is leaving, to it until `until`.
    Deletes expired redirects on the way."""
    await db.execute(
        delete(SubdomainRedirect).where(
            (SubdomainRedirect.subdomain == old) | (SubdomainRedirect.expires_at <= utc_now())
        )
    )
    db.add(SubdomainRedirect(subdomain=old, municipality_id=municipality.id, expires_at=until))


class Redirect(NamedTuple):
    target: str  # the municipality's current subdomain
    expires_at: datetime


async def find_redirect(db: AsyncSession, subdomain: str) -> Redirect | None:
    """Where a request for `subdomain` goes, if it is an old one still redirecting:
    the municipality's current subdomain, however often it was renamed since, until
    the redirect expires. None if it is not (or no longer) redirected."""
    row = (
        await db.execute(
            select(Municipality.subdomain, SubdomainRedirect.expires_at)
            .join(SubdomainRedirect, SubdomainRedirect.municipality_id == Municipality.id)
            .where(
                SubdomainRedirect.subdomain == subdomain, SubdomainRedirect.expires_at > utc_now()
            )
        )
    ).one_or_none()
    return None if row is None else Redirect(row.subdomain, row.expires_at)
