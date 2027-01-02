"""Photographs and their versions, sources, placement and private use permissions.

The municipality owns the record. Storage keys are relative to its namespace.
Load the private relationship explicitly with selectinload(Photograph.use_permission)
for editing or checking rights. A public query never fetches it implicitly.
"""

import enum
import uuid
from datetime import date, datetime
from typing import Any

from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ColumnElement,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    and_,
    event,
    false,
    func,
    inspect,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.config import get_settings
from app.db import SRID, Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now
from app.models.user import User
from app.rights import RIGHTS_URIS, CreativeCommons, RightsStatus, project_licenses
from app.storage.keys import MAX_KEY_LENGTH


class DatePrecision(enum.StrEnum):
    DAY = "day"
    MONTH = "month"
    YEAR = "year"
    DECADE = "decade"
    UNKNOWN = "unknown"


class SubjectStatus(enum.StrEnum):
    STANDING = "standing"
    ALTERED = "altered"
    GONE = "gone"
    UNKNOWN = "unknown"


class PhotoStatus(enum.StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    UNPUBLISHED = "unpublished"
    ARCHIVED = "archived"
    HIDDEN_BY_CLAIM = "hidden_by_claim"

    @property
    def admin_transitions(self) -> tuple["PhotoStatus", ...]:
        """Only the copyright process may enter or leave HIDDEN_BY_CLAIM."""
        match self:
            case PhotoStatus.DRAFT:
                return PhotoStatus.PUBLISHED, PhotoStatus.ARCHIVED
            case PhotoStatus.PUBLISHED:
                return PhotoStatus.UNPUBLISHED, PhotoStatus.ARCHIVED
            case PhotoStatus.UNPUBLISHED:
                return (PhotoStatus.ARCHIVED,)
            case PhotoStatus.ARCHIVED | PhotoStatus.HIDDEN_BY_CLAIM:
                return ()


class ImageKind(enum.StrEnum):
    ORIGINAL = "original"
    RESTORED = "restored"
    COLORIZED = "colorized"
    PRESENT_DAY = "present_day"


ALTERED = (ImageKind.RESTORED, ImageKind.COLORIZED)


class DerivativeStatus(enum.StrEnum):
    ABSENT = "absent"  # Drafts have no public copies.
    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class PermissionBasis(enum.StrEnum):
    PUBLIC_DOMAIN = "public_domain"
    OPEN_LICENSE = "open_license"
    PERMISSION_GRANTED = "permission_granted"
    OWNED_BY_MUNICIPALITY = "owned_by_municipality"
    UNKNOWN_RISK_ACCEPTED = "unknown_risk_accepted"


class PermissionScope(enum.StrEnum):
    DISPLAY_ONLY = "display_only"
    DISPLAY_AND_DERIVATIVES = "display_and_derivatives"


def _enum(kind: type[enum.StrEnum]) -> Enum:
    return Enum(
        kind,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda members: [member.value for member in members],
    )


class ArchivalSource(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "archival_source"

    # NULL for a source shared across municipalities.
    municipality_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("municipality.id"), index=True
    )
    name: Mapped[str]
    collection: Mapped[str | None]
    identifier: Mapped[str | None]  # Call number or catalog ID.
    url: Mapped[str | None]
    attribution: Mapped[str | None]
    notes: Mapped[str | None]


class _PublicRights:
    """An unset status on a draft differs from an explicit finding of 'unknown'."""

    rights_status: Mapped[RightsStatus | None] = mapped_column(_enum(RightsStatus))
    license: Mapped[CreativeCommons | None] = mapped_column(_enum(CreativeCommons))
    rights_note: Mapped[str | None]
    rights_holder: Mapped[str | None]
    credit: Mapped[str | None]

    @property
    def rights_uri(self) -> str | None:
        if self.license is not None:
            return self.license.uri
        return RIGHTS_URIS.get(self.rights_status) if self.rights_status is not None else None


_LICENSE_MATCHES_STATUS = (
    "(rights_status IS NOT DISTINCT FROM 'creative_commons') = (license IS NOT NULL)"
)


class Photograph(_PublicRights, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "photograph"
    __table_args__ = (
        CheckConstraint(_LICENSE_MATCHES_STATUS, name="license_matches_status"),
        CheckConstraint("status <> 'published' OR published_at IS NOT NULL", name="published_at"),
        # Inclusive bounds support overlap queries for both single dates and ranges.
        # Coarse dates cover whole units, e.g. the 1920s span 1920-01-01 to 1929-12-31.
        CheckConstraint(
            "(date_precision = 'unknown' AND date_start IS NULL AND date_end IS NULL"
            " AND NOT date_is_estimate) OR (date_precision <> 'unknown'"
            " AND date_start IS NOT NULL AND date_end IS NOT NULL AND date_start <= date_end)",
            name="date_bounds",
        ),
        CheckConstraint(
            "date_precision = 'unknown' OR ("
            "date_trunc(date_precision, date_start::timestamp) = date_start AND "
            "date_trunc(date_precision, (date_end + 1)::timestamp) = date_end + 1)",
            name="whole_date_units",
        ),
        *(
            Index(
                f"ix_photograph_{column}_trgm",
                column,
                postgresql_using="gin",
                postgresql_ops={column: "gin_trgm_ops"},
            )
            for column in ("title", "historical_address", "current_address")
        ),
    )

    municipality_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("municipality.id"), index=True)
    # The UUID identifies the permalink. A draft may have no title or slug yet.
    slug: Mapped[str | None]
    title: Mapped[str | None]
    text: Mapped[str | None]  # Markdown
    alt_text: Mapped[str | None]
    date_start: Mapped[date | None]
    date_end: Mapped[date | None]
    date_precision: Mapped[DatePrecision] = mapped_column(
        _enum(DatePrecision), server_default="unknown"
    )
    date_is_estimate: Mapped[bool] = mapped_column(server_default=false())
    historical_address: Mapped[str | None]
    current_address: Mapped[str | None]
    subject_status: Mapped[SubjectStatus] = mapped_column(
        _enum(SubjectStatus), server_default="unknown"
    )
    photographer: Mapped[str | None]
    archival_source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("archival_source.id"), index=True
    )
    status: Mapped[PhotoStatus] = mapped_column(_enum(PhotoStatus), server_default="draft")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    # Confirmation of the right to display the original is separate from its license.
    sharing_confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    sharing_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    use_permission: Mapped["UsePermission | None"] = relationship(
        lazy="raise", cascade="all, delete-orphan", passive_deletes=True
    )

    @hybrid_property
    def is_public(self) -> bool:
        return self.status == PhotoStatus.PUBLISHED

    @is_public.inplace.expression
    @classmethod
    def _is_public_expression(cls) -> ColumnElement[bool]:
        return cls.status == PhotoStatus.PUBLISHED

    @classmethod
    def has_original(cls) -> ColumnElement[bool]:
        """Check for the original asset row even when the query joins another version."""
        return (
            select(ImageAsset.id)
            .where(ImageAsset.photograph_id == cls.id, ImageAsset.kind == ImageKind.ORIGINAL)
            .correlate(cls)
            .exists()
        )


# Group originals with identical choices so publication queries use a short
# list of IN clauses derived from the same rule as the upload form.
_LICENSE_GROUPS: dict[frozenset[CreativeCommons], list[CreativeCommons]] = {}
for _original in CreativeCommons:
    _choices = project_licenses(RightsStatus.CREATIVE_COMMONS, _original)
    if _choices.allowed and _original != CreativeCommons.CC0:
        _LICENSE_GROUPS.setdefault(_choices.allowed, []).append(_original)


class ImageAsset(_PublicRights, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "image_asset"
    __activity_exclude__ = ("thumbnail_checksum", "web_checksums")
    __table_args__ = (
        Index(
            "uq_image_asset_original",
            "photograph_id",
            unique=True,
            postgresql_where=text("kind = 'original'"),
        ),
        CheckConstraint("storage_key LIKE 'originals/_%'", name="private_storage"),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="sha256"),
        CheckConstraint(
            "received_width > 0 AND received_height > 0 AND stored_width > 0"
            " AND stored_height > 0 AND file_size > 0",
            name="positive_sizes",
        ),
        CheckConstraint(_LICENSE_MATCHES_STATUS, name="license_matches_status"),
        CheckConstraint(
            "NOT made_by_project OR (kind IN ('restored', 'colorized') AND license IS NOT NULL)",
            name="project_version",
        ),
        CheckConstraint(
            "(checked_against_original_by IS NULL) = (checked_against_original_at IS NULL)",
            name="check_complete",
        ),
    )

    photograph_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("photograph.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ImageKind] = mapped_column(_enum(ImageKind))
    storage_key: Mapped[str] = mapped_column(String(MAX_KEY_LENGTH), unique=True)
    checksum: Mapped[str] = mapped_column(String(64), index=True)  # SHA-256 before resizing
    # Recognize either private WebP downloaded and uploaded again as an original.
    stored_checksum: Mapped[str | None] = mapped_column(String(64))
    thumbnail_checksum: Mapped[str | None] = mapped_column(String(64))
    received_width: Mapped[int]
    received_height: Mapped[int]
    stored_width: Mapped[int]
    stored_height: Mapped[int]
    mime_type: Mapped[str]
    file_size: Mapped[int] = mapped_column(BigInteger)
    # For colorizations, False explicitly labels a non-AI interpretation.
    # None means the editor has not chosen a label yet.
    is_ai_generated: Mapped[bool | None]
    checked_against_original_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app_user.id"))
    checked_against_original_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    made_by_project: Mapped[bool] = mapped_column(server_default=false())
    capture_date: Mapped[date | None]
    sharing_confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    sharing_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sort_order: Mapped[int] = mapped_column(server_default="0")
    derivative_status: Mapped[DerivativeStatus] = mapped_column(
        _enum(DerivativeStatus), server_default="absent"
    )
    # Actual WebP widths, "thumb" and "og" mapped to namespace-relative keys.
    derivative_keys: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")
    # A downloaded copy of an altered version can outlive its public URL.
    web_checksums: Mapped[list[str]] = mapped_column(ARRAY(String(64)), server_default="{}")

    def matches_upload(self, checksum: str) -> bool:
        """Recognize the source, both private WebPs and generated web copies."""
        if checksum in (self.checksum, self.stored_checksum, self.thumbnail_checksum):
            return True
        # For older copies only the first 24 hex digits survived in the filename.
        return checksum.startswith(tuple(self.web_checksums))

    @property
    def needs_review(self) -> bool:
        return self.kind == ImageKind.COLORIZED or (
            self.kind == ImageKind.RESTORED and self.is_ai_generated is True
        )

    @classmethod
    def license_allows_publication(cls) -> ColumnElement[bool]:
        """Requires the parent Photograph in the query (or outer query)."""
        return or_(
            ~cls.made_by_project,
            Photograph.license.is_(None),
            Photograph.license == CreativeCommons.CC0,
            *(
                Photograph.license.in_(originals) & cls.license.in_(sorted(allowed))
                for allowed, originals in _LICENSE_GROUPS.items()
            ),
        )

    @classmethod
    def can_publish(cls) -> ColumnElement[bool]:
        return cls.review_allows_publication() & cls.license_allows_publication()

    @classmethod
    def review_allows_publication(cls) -> ColumnElement[bool]:
        """Also applies to versions added or invalidated after publication."""
        named_reviewer = (
            select(User.id)
            .where(User.id == cls.checked_against_original_by, User.display_name.op("~")(r"\S"))
            .correlate(cls)
            .exists()
        )
        return or_(
            cls.kind.in_([ImageKind.ORIGINAL, ImageKind.PRESENT_DAY]),
            and_(cls.kind == ImageKind.RESTORED, cls.is_ai_generated.is_not(True)),
            and_(
                cls.is_ai_generated.is_not(None),
                cls.checked_against_original_at.is_not(None),
                named_reviewer,
            ),
        )

    @property
    def web_widths(self) -> list[int]:
        return sorted(int(label) for label in self.derivative_keys if label.isdecimal())

    @property
    def thumbnail_key(self) -> str:
        return f"thumbs/{self.photograph_id}/{self.id}.webp"

    def __init__(self, *, photo: Photograph | None = None, **kwargs: Any) -> None:
        # The job for a new version needs its asset ID before the first flush.
        kwargs.setdefault("id", uuid.uuid4())
        if photo is not None:
            kwargs["photograph_id"] = photo.id
        super().__init__(**kwargs)
        if self.made_by_project:
            self.rights_status = RightsStatus.CREATIVE_COMMONS
            # With only a foreign key, wait for the session to load the original.
            if photo is not None or self.photograph_id is None:
                self._check_project_license(photo)

    def _check_project_license(self, photo: Photograph | None) -> None:
        choices = project_licenses(
            photo.rights_status if photo else None,
            photo.license if photo else None,
            get_settings().derivative_license,
        )
        if self.license is None:
            self.license = choices.default
        if self.license not in choices.allowed:
            raise ValueError("Project license is incompatible with the original.")

    def has_compatible_license(self, photo: Photograph) -> bool:
        return (
            not self.made_by_project
            or self.license in project_licenses(photo.rights_status, photo.license).allowed
        )


class PhotoMove(Base):
    """Previous private storage location until the worker finishes the transfer."""

    __tablename__ = "photo_move"

    photograph_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("photograph.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str]


class PrivateFileRemoval(Base):
    """A retired file, including its namespace, until storage confirms deletion."""

    __tablename__ = "private_file_removal"
    __table_args__ = (
        CheckConstraint("key ~ '^[^/]+/(originals|thumbs|permissions)/'", name="private_folder"),
    )

    key: Mapped[str] = mapped_column(String(MAX_KEY_LENGTH), primary_key=True)


class WebFileSet(Base):
    """Everything a worker might have written, including interrupted uploads.

    Intentionally outlives its asset so deletion and replacement cannot lose
    the keys needed to remove objects and purge the CDN.
    """

    __tablename__ = "web_file_set"

    asset_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    namespace: Mapped[str]
    paths: Mapped[list[str]] = mapped_column(ARRAY(String))


@event.listens_for(Session, "before_flush")
def _publication_changes(session: Session, context: object, instances: object) -> None:
    """Queue one reconciliation per affected version only after commit.

    Publication checks belong to the caller. This also covers a claim changing
    the status, a replacement with a fresh ID and a replacement in place.
    """
    affected: set[uuid.UUID] = set()
    for photo in session.dirty | session.deleted:
        if not isinstance(photo, Photograph):
            continue
        attrs = inspect(photo).attrs
        changing_status = photo in session.deleted or attrs.status.history.has_changes()
        if not changing_status and not (attrs.license.history.has_changes() and photo.is_public):
            continue
        # Serialize with publication workers before touching any asset rows.
        session.scalar(select(Photograph.id).where(Photograph.id == photo.id).with_for_update())
        published = photo not in session.deleted and photo.is_public
        for asset in session.scalars(
            select(ImageAsset).where(ImageAsset.photograph_id == photo.id)
        ):
            if not changing_status and not asset.made_by_project:
                continue
            if published and asset.has_compatible_license(photo):
                if not changing_status and asset.derivative_status != DerivativeStatus.ABSENT:
                    continue
                asset.derivative_status = DerivativeStatus.PENDING
            else:
                asset.derivative_status = DerivativeStatus.ABSENT
                asset.derivative_keys = {}
            affected.add(asset.id)

    new_photos = {p.id: p for p in session.new if isinstance(p, Photograph)}
    for version in session.new | session.dirty | session.deleted:
        if not isinstance(version, ImageAsset):
            continue
        if version in session.deleted:
            if version.derivative_status != DerivativeStatus.ABSENT:
                affected.add(version.id)
            continue

        fields = inspect(version).attrs
        license_changed = version in session.new or any(
            fields[field].history.has_changes()
            for field in ("license", "made_by_project", "photograph_id")
        )
        if not license_changed and not any(
            fields[field].history.has_changes()
            for field in (
                "storage_key",
                "checked_against_original_at",
                "checked_against_original_by",
                "is_ai_generated",
            )
        ):
            continue
        parent = new_photos.get(version.photograph_id) or session.get(
            Photograph, version.photograph_id
        )
        if parent is None:
            continue
        if version.made_by_project and license_changed:
            version._check_project_license(parent)
        if not parent.is_public:
            continue
        version.derivative_keys = {}
        unreviewed = version.needs_review and version.checked_against_original_at is None
        if unreviewed or not version.has_compatible_license(parent):
            version.derivative_status = DerivativeStatus.ABSENT
            if version in session.new:
                continue
        else:
            version.derivative_status = DerivativeStatus.PENDING
        affected.add(version.id)
    if affected:
        from app.images.jobs import update_web_images
        from app.jobs import enqueue

        for asset_id in affected:
            enqueue(update_web_images, str(asset_id), session=session)


class UsePermission(Base):
    """Private reason the project may show this photograph. Scope applies to grants."""

    __tablename__ = "use_permission"
    __activity_exclude__ = ("granted_by", "granted_on", "notes")

    photograph_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("photograph.id", ondelete="CASCADE"), primary_key=True
    )
    # A draft may have evidence before the basis has been established.
    basis: Mapped[PermissionBasis | None] = mapped_column(_enum(PermissionBasis))
    granted_by: Mapped[str | None]
    granted_on: Mapped[date | None]
    scope: Mapped[PermissionScope | None] = mapped_column(_enum(PermissionScope))
    notes: Mapped[str | None]
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now()
    )
    documents: Mapped[list["PermissionDocument"]] = relationship(
        lazy="raise", cascade="all, delete-orphan", passive_deletes=True
    )


class PermissionDocument(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "permission_document"
    __activity_exclude__ = ("filename",)

    photograph_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("use_permission.photograph_id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str]

    @property
    def storage_key(self) -> str:
        """Relative to storage.namespace(municipality.storage_key) after flush.

        The supplied filename is for display only and can never choose a public path.
        """
        if self.photograph_id is None or self.id is None:
            raise ValueError("flush the document before using its storage key")
        return f"permissions/{self.photograph_id}/{self.id}"


def derivatives_allowed(photo: Photograph) -> bool:
    """May the project make and display altered versions under the recorded basis?"""
    permission = photo.use_permission
    if permission is None or permission.scope == PermissionScope.DISPLAY_ONLY:
        return False
    # A conflicting record must not bypass a NoDerivatives license (M1.034).
    if photo.license is not None and not photo.license.allows_adaptations:
        return False
    if permission.basis == PermissionBasis.OPEN_LICENSE:
        return photo.rights_status == RightsStatus.CREATIVE_COMMONS and photo.license is not None
    if permission.basis == PermissionBasis.PERMISSION_GRANTED:
        return permission.scope == PermissionScope.DISPLAY_AND_DERIVATIVES
    return permission.basis in (
        PermissionBasis.PUBLIC_DOMAIN,
        PermissionBasis.OWNED_BY_MUNICIPALITY,
    )


class GeographicLocation(Base):
    __tablename__ = "geographic_location"
    __table_args__ = (
        CheckConstraint("bearing >= 0 AND bearing < 360", name="bearing"),
        CheckConstraint("field_of_view BETWEEN 10 AND 120", name="field_of_view"),
        CheckConstraint("tilt BETWEEN -90 AND 90", name="tilt"),
        CheckConstraint("accuracy_metres >= 0 AND accuracy_metres < 'Infinity'", name="accuracy"),
    )

    photograph_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("photograph.id", ondelete="CASCADE"), primary_key=True
    )
    subject: Mapped[WKBElement | None] = mapped_column(Geometry("POINT", srid=SRID))
    camera: Mapped[WKBElement | None] = mapped_column(
        Geometry("POINT", srid=SRID, spatial_index=False)
    )
    bearing: Mapped[float | None]
    field_of_view: Mapped[float | None]
    tilt: Mapped[float] = mapped_column(server_default="0")
    viewing_spot: Mapped[WKBElement | None] = mapped_column(
        Geometry("POINT", srid=SRID, spatial_index=False)
    )
    same_as_camera: Mapped[bool] = mapped_column(server_default=false())
    location_is_estimate: Mapped[bool] = mapped_column(server_default=false())
    direction_is_estimate: Mapped[bool] = mapped_column(server_default=false())
    accuracy_metres: Mapped[float | None]

    @hybrid_property
    def ar_ready(self) -> bool:
        return self.camera is not None and self.bearing is not None

    @ar_ready.inplace.expression
    @classmethod
    def _ar_ready_expression(cls) -> ColumnElement[bool]:
        return cls.camera.is_not(None) & cls.bearing.is_not(None)
