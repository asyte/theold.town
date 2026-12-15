"""Photographs, versions, locations, sources and permissions

Revision ID: cdb281acfd0c
Revises: 33bf5ca843c8
Create Date: 2026-12-15 10:42:27.385348
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry

revision: str = "cdb281acfd0c"
down_revision: str | Sequence[str] | None = "33bf5ca843c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "archival_source",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("municipality_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("collection", sa.String(), nullable=True),
        sa.Column("identifier", sa.String(), nullable=True),
        sa.Column("url", sa.String(), nullable=True),
        sa.Column("attribution", sa.String(), nullable=True),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["municipality_id"],
            ["municipality.id"],
            name=op.f("fk_archival_source_municipality_id_municipality"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_archival_source")),
    )
    op.create_index(
        op.f("ix_archival_source_municipality_id"),
        "archival_source",
        ["municipality_id"],
        unique=False,
    )
    op.create_table(
        "photograph",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("municipality_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("text", sa.String(), nullable=True),
        sa.Column("alt_text", sa.String(), nullable=True),
        sa.Column("date_start", sa.Date(), nullable=True),
        sa.Column("date_end", sa.Date(), nullable=True),
        sa.Column(
            "date_precision",
            sa.Enum(
                "day",
                "month",
                "year",
                "decade",
                "unknown",
                name="dateprecision",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="unknown",
            nullable=False,
        ),
        sa.Column(
            "date_is_estimate", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("historical_address", sa.String(), nullable=True),
        sa.Column("current_address", sa.String(), nullable=True),
        sa.Column("photographer", sa.String(), nullable=True),
        sa.Column("archival_source_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "draft",
                "published",
                "unpublished",
                "archived",
                "hidden_by_claim",
                name="photostatus",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="draft",
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "rights_status",
            sa.Enum(
                "public_domain",
                "probably_public_domain",
                "creative_commons",
                "in_copyright_with_permission",
                "owned_by_municipality",
                "unknown",
                name="rightsstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "license",
            sa.Enum(
                "CC0",
                "CC-BY-4.0",
                "CC-BY-SA-4.0",
                "CC-BY-ND-4.0",
                "CC-BY-NC-4.0",
                "CC-BY-NC-SA-4.0",
                "CC-BY-NC-ND-4.0",
                name="creativecommons",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("rights_note", sa.String(), nullable=True),
        sa.Column("rights_holder", sa.String(), nullable=True),
        sa.Column("credit", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(date_precision = 'unknown' AND date_start IS NULL AND date_end IS NULL"
            " AND NOT date_is_estimate) OR (date_precision <> 'unknown'"
            " AND date_start IS NOT NULL AND date_end IS NOT NULL AND date_start <= date_end)",
            name=op.f("ck_photograph_date_bounds"),
        ),
        sa.CheckConstraint(
            "(rights_status IS NOT DISTINCT FROM 'creative_commons') = (license IS NOT NULL)",
            name=op.f("ck_photograph_license_matches_status"),
        ),
        sa.CheckConstraint(
            "date_precision = 'unknown' OR ("
            "date_trunc(date_precision, date_start::timestamp) = date_start AND "
            "date_trunc(date_precision, (date_end + 1)::timestamp) = date_end + 1)",
            name=op.f("ck_photograph_whole_date_units"),
        ),
        sa.CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL",
            name=op.f("ck_photograph_published_at"),
        ),
        sa.ForeignKeyConstraint(
            ["archival_source_id"],
            ["archival_source.id"],
            name=op.f("fk_photograph_archival_source_id_archival_source"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name=op.f("fk_photograph_created_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["municipality_id"],
            ["municipality.id"],
            name=op.f("fk_photograph_municipality_id_municipality"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_photograph")),
    )
    op.create_index(
        op.f("ix_photograph_archival_source_id"), "photograph", ["archival_source_id"], unique=False
    )
    op.create_index(
        "ix_photograph_current_address_trgm",
        "photograph",
        ["current_address"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"current_address": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_photograph_historical_address_trgm",
        "photograph",
        ["historical_address"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"historical_address": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_photograph_municipality_id"), "photograph", ["municipality_id"], unique=False
    )
    op.create_index(
        "ix_photograph_title_trgm",
        "photograph",
        ["title"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.create_geospatial_table(
        "geographic_location",
        sa.Column("photograph_id", sa.Uuid(), nullable=False),
        sa.Column(
            "subject",
            Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column(
            "camera",
            Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column("bearing", sa.Double(), nullable=True),
        sa.Column("field_of_view", sa.Double(), nullable=True),
        sa.Column("tilt", sa.Double(), server_default="0", nullable=False),
        sa.Column(
            "viewing_spot",
            Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column(
            "location_is_estimate", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "direction_is_estimate", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("accuracy_metres", sa.Double(), nullable=True),
        sa.CheckConstraint(
            "accuracy_metres >= 0 AND accuracy_metres < 'Infinity'",
            name=op.f("ck_geographic_location_accuracy"),
        ),
        sa.CheckConstraint(
            "bearing >= 0 AND bearing < 360", name=op.f("ck_geographic_location_bearing")
        ),
        sa.CheckConstraint(
            "field_of_view BETWEEN 10 AND 120", name=op.f("ck_geographic_location_field_of_view")
        ),
        sa.CheckConstraint("tilt BETWEEN -90 AND 90", name=op.f("ck_geographic_location_tilt")),
        sa.ForeignKeyConstraint(
            ["photograph_id"],
            ["photograph.id"],
            name=op.f("fk_geographic_location_photograph_id_photograph"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("photograph_id", name=op.f("pk_geographic_location")),
    )
    op.create_geospatial_index(
        "idx_geographic_location_subject",
        "geographic_location",
        ["subject"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.create_table(
        "image_asset",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("photograph_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "original",
                "restored",
                "colorized",
                "present_day",
                name="imagekind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("received_width", sa.Integer(), nullable=False),
        sa.Column("received_height", sa.Integer(), nullable=False),
        sa.Column("stored_width", sa.Integer(), nullable=False),
        sa.Column("stored_height", sa.Integer(), nullable=False),
        sa.Column("mime_type", sa.String(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("is_ai_generated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("checked_against_original_by", sa.Uuid(), nullable=True),
        sa.Column("checked_against_original_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("made_by_project", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("capture_date", sa.Date(), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "derivative_status",
            sa.Enum(
                "absent",
                "pending",
                "running",
                "ready",
                "failed",
                name="derivativestatus",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="absent",
            nullable=False,
        ),
        sa.Column(
            "rights_status",
            sa.Enum(
                "public_domain",
                "probably_public_domain",
                "creative_commons",
                "in_copyright_with_permission",
                "owned_by_municipality",
                "unknown",
                name="rightsstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "license",
            sa.Enum(
                "CC0",
                "CC-BY-4.0",
                "CC-BY-SA-4.0",
                "CC-BY-ND-4.0",
                "CC-BY-NC-4.0",
                "CC-BY-NC-SA-4.0",
                "CC-BY-NC-ND-4.0",
                name="creativecommons",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("rights_note", sa.String(), nullable=True),
        sa.Column("rights_holder", sa.String(), nullable=True),
        sa.Column("credit", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(rights_status IS NOT DISTINCT FROM 'creative_commons') = (license IS NOT NULL)",
            name=op.f("ck_image_asset_license_matches_status"),
        ),
        sa.CheckConstraint(
            "NOT made_by_project OR (kind IN ('restored', 'colorized') AND license IS NOT NULL)",
            name=op.f("ck_image_asset_project_version"),
        ),
        sa.CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name=op.f("ck_image_asset_sha256")),
        sa.CheckConstraint(
            "storage_key LIKE 'originals/_%'", name=op.f("ck_image_asset_private_storage")
        ),
        sa.CheckConstraint(
            "(checked_against_original_by IS NULL) = (checked_against_original_at IS NULL)",
            name=op.f("ck_image_asset_check_complete"),
        ),
        sa.CheckConstraint(
            "received_width > 0 AND received_height > 0 AND stored_width > 0"
            " AND stored_height > 0 AND file_size > 0",
            name=op.f("ck_image_asset_positive_sizes"),
        ),
        sa.ForeignKeyConstraint(
            ["checked_against_original_by"],
            ["app_user.id"],
            name=op.f("fk_image_asset_checked_against_original_by_app_user"),
        ),
        sa.ForeignKeyConstraint(
            ["photograph_id"],
            ["photograph.id"],
            name=op.f("fk_image_asset_photograph_id_photograph"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_image_asset")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_image_asset_storage_key")),
    )
    op.create_index(op.f("ix_image_asset_checksum"), "image_asset", ["checksum"], unique=False)
    op.create_index(
        op.f("ix_image_asset_photograph_id"), "image_asset", ["photograph_id"], unique=False
    )
    op.create_index(
        "uq_image_asset_original",
        "image_asset",
        ["photograph_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'original'"),
    )
    op.create_table(
        "use_permission",
        sa.Column("photograph_id", sa.Uuid(), nullable=False),
        sa.Column(
            "basis",
            sa.Enum(
                "public_domain",
                "open_license",
                "permission_granted",
                "owned_by_municipality",
                "unknown_risk_accepted",
                name="permissionbasis",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("granted_by", sa.String(), nullable=True),
        sa.Column("granted_on", sa.Date(), nullable=True),
        sa.Column(
            "scope",
            sa.Enum(
                "display_only",
                "display_and_derivatives",
                name="permissionscope",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["photograph_id"],
            ["photograph.id"],
            name=op.f("fk_use_permission_photograph_id_photograph"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"],
            ["app_user.id"],
            name=op.f("fk_use_permission_recorded_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("photograph_id", name=op.f("pk_use_permission")),
    )
    op.create_table(
        "permission_document",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("photograph_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["photograph_id"],
            ["use_permission.photograph_id"],
            name=op.f("fk_permission_document_photograph_id_use_permission"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_permission_document")),
    )
    op.create_index(
        op.f("ix_permission_document_photograph_id"),
        "permission_document",
        ["photograph_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_municipality_cover_photo_id_photograph"),
        "municipality",
        "photograph",
        ["cover_photo_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_municipality_cover_photo_id_photograph"), "municipality", type_="foreignkey"
    )
    op.drop_table("permission_document")
    op.drop_table("use_permission")
    op.drop_table("image_asset")
    op.drop_geospatial_table("geographic_location")
    op.drop_table("photograph")
    op.drop_table("archival_source")
