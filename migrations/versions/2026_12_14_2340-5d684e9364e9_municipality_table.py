"""Add the municipality table and the foreign keys that wait for it (M1.022).

The foreign keys from app_user (M1.013), activity_entry (M1.020) and
user_session (M1.021) refuse a delete, except the switcher's choice, which is
cleared. A trigger keeps `storage_key` from changing once the row exists.

Revision ID: 5d684e9364e9
Revises: 02b29e684641
Create Date: 2026-12-14 23:40:49.123923
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry

revision: str = "5d684e9364e9"
down_revision: str | Sequence[str] | None = "02b29e684641"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_geospatial_table(
        "municipality",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("state_or_region", sa.String(length=100), server_default="", nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("subdomain", sa.String(length=63), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("cover_photo_id", sa.Uuid(), nullable=True),
        sa.Column("languages", sa.ARRAY(sa.String(length=35)), nullable=False),
        sa.Column("default_language", sa.String(length=35), nullable=False),
        sa.Column(
            "plan",
            sa.Enum("free", "paid", name="municipalityplan", native_enum=False, length=20),
            server_default="free",
            nullable=False,
        ),
        sa.Column("plan_override", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "draft",
                "published",
                "archived",
                name="municipalitystatus",
                native_enum=False,
                length=20,
            ),
            server_default="draft",
            nullable=False,
        ),
        sa.Column(
            "default_center",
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
        sa.Column("default_zoom", sa.SmallInteger(), nullable=True),
        sa.Column(
            "tile_areas",
            Geometry(
                geometry_type="MULTIPOLYGON",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
            ),
            nullable=True,
        ),
        sa.Column("tiles_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "tiles_status",
            sa.Enum(
                "pending",
                "running",
                "ready",
                "failed",
                name="tilesstatus",
                native_enum=False,
                length=20,
            ),
            nullable=True,
        ),
        sa.Column("storage_key", sa.String(length=63), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("country ~ '^[A-Z]{2}$'", name=op.f("ck_municipality_country_format")),
        sa.CheckConstraint("plan IN ('free', 'paid')", name=op.f("ck_municipality_plan")),
        sa.CheckConstraint(
            "status <> 'archived' OR archived_at IS NOT NULL",
            name=op.f("ck_municipality_archived_at_set"),
        ),
        sa.CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL",
            name=op.f("ck_municipality_published_at_set"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')", name=op.f("ck_municipality_status")
        ),
        sa.CheckConstraint(
            "storage_key ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?$'"
            " AND length(storage_key) BETWEEN 3 AND 63",
            name=op.f("ck_municipality_storage_key_format"),
        ),
        sa.CheckConstraint(
            "subdomain ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?$' AND length(subdomain) BETWEEN 3 AND 63",
            name=op.f("ck_municipality_subdomain_format"),
        ),
        sa.CheckConstraint(
            "tiles_status IN ('pending', 'running', 'ready', 'failed')",
            name=op.f("ck_municipality_tiles_status"),
        ),
        sa.CheckConstraint(
            "(default_center IS NULL) = (default_zoom IS NULL)",
            name=op.f("ck_municipality_default_view_complete"),
        ),
        sa.CheckConstraint(
            "default_language = ANY (languages)",
            name=op.f("ck_municipality_default_language_listed"),
        ),
        sa.CheckConstraint(
            "default_zoom BETWEEN 0 AND 22", name=op.f("ck_municipality_default_zoom_range")
        ),
        sa.CheckConstraint("length(name) > 0", name=op.f("ck_municipality_name_not_empty")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_municipality")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_municipality_storage_key")),
        sa.UniqueConstraint("subdomain", name=op.f("uq_municipality_subdomain")),
    )
    op.create_geospatial_index(
        "idx_municipality_default_center",
        "municipality",
        ["default_center"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.create_geospatial_index(
        "idx_municipality_tile_areas",
        "municipality",
        ["tile_areas"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.execute(
        """
        CREATE FUNCTION municipality_storage_key_unchanged() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'a municipality''s storage key never changes'
                USING ERRCODE = 'check_violation';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER municipality_storage_key_unchanged
        BEFORE UPDATE OF storage_key ON municipality
        FOR EACH ROW WHEN (OLD.storage_key IS DISTINCT FROM NEW.storage_key)
        EXECUTE FUNCTION municipality_storage_key_unchanged()
        """
    )

    # Until now these columns could hold any ID. No municipality exists yet, so
    # every ID is dangling: clear them (a representative's cannot be cleared, and
    # none exist before phase 3, so one makes the foreign key fail loudly).
    op.execute("UPDATE user_session SET municipality_id = NULL")
    op.execute("UPDATE activity_entry SET municipality_id = NULL")
    op.create_foreign_key(
        op.f("fk_activity_entry_municipality_id_municipality"),
        "activity_entry",
        "municipality",
        ["municipality_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_app_user_municipality_id_municipality"),
        "app_user",
        "municipality",
        ["municipality_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_user_session_municipality_id_municipality"),
        "user_session",
        "municipality",
        ["municipality_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_user_session_municipality_id_municipality"), "user_session", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_app_user_municipality_id_municipality"), "app_user", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_activity_entry_municipality_id_municipality"), "activity_entry", type_="foreignkey"
    )
    op.execute("DROP TRIGGER municipality_storage_key_unchanged ON municipality")
    op.execute("DROP FUNCTION municipality_storage_key_unchanged()")
    op.drop_geospatial_index(
        "idx_municipality_tile_areas",
        table_name="municipality",
        postgresql_using="gist",
        column_name="tile_areas",
    )
    op.drop_geospatial_index(
        "idx_municipality_default_center",
        table_name="municipality",
        postgresql_using="gist",
        column_name="default_center",
    )
    op.drop_geospatial_table("municipality")
