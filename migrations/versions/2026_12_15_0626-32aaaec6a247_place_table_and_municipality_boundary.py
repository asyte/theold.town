"""Add the place table (the Census Gazetteer, searched by trigram) and the
municipality's official outline: boundary, boundary_source, census_geoid (M1.037).

Revision ID: 32aaaec6a247
Revises: 645a1e8169ee
Create Date: 2026-12-15 06:26:46.217702
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry

revision: str = "32aaaec6a247"
down_revision: str | Sequence[str] | None = "645a1e8169ee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_geospatial_table(
        "place",
        sa.Column("geoid", sa.String(length=10), nullable=False),
        sa.Column(
            "level",
            sa.Enum("place", "county_subdivision", name="placelevel", native_enum=False, length=20),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=60), nullable=False),
        sa.Column("county", sa.String(length=120), nullable=False),
        sa.Column("state", sa.String(length=2), nullable=False),
        sa.Column("search_name", sa.String(length=120), nullable=False),
        sa.Column(
            "location",
            Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("land_area", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("geoid", name=op.f("pk_place")),
    )
    op.create_geospatial_index(
        "idx_place_location",
        "place",
        ["location"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.create_index(
        "ix_place_search_name_trgm",
        "place",
        ["search_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"search_name": "gin_trgm_ops"},
    )
    op.add_geospatial_column(
        "municipality",
        sa.Column(
            "boundary",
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
    )
    op.add_column(
        "municipality",
        sa.Column(
            "boundary_source",
            sa.Enum("tigerweb", "nominatim", name="boundarysource", native_enum=False, length=20),
            nullable=True,
        ),
    )
    op.add_column("municipality", sa.Column("census_geoid", sa.String(length=10), nullable=True))
    op.create_check_constraint(
        op.f("ck_municipality_boundary_source"),
        "municipality",
        "boundary_source IN ('tigerweb', 'nominatim')",
    )
    op.create_check_constraint(
        op.f("ck_municipality_boundary_source_set"),
        "municipality",
        "(boundary IS NULL) = (boundary_source IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_municipality_census_geoid_format"),
        "municipality",
        "census_geoid ~ '^[0-9]{7,10}$'",
    )
    op.create_geospatial_index(
        "idx_municipality_boundary",
        "municipality",
        ["boundary"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )


def downgrade() -> None:
    op.drop_geospatial_index(
        "idx_municipality_boundary",
        table_name="municipality",
        postgresql_using="gist",
        column_name="boundary",
    )
    for name in ("census_geoid_format", "boundary_source_set", "boundary_source"):
        op.drop_constraint(op.f(f"ck_municipality_{name}"), "municipality", type_="check")
    op.drop_column("municipality", "census_geoid")
    op.drop_column("municipality", "boundary_source")
    op.drop_geospatial_column("municipality", "boundary")
    op.drop_index(
        "ix_place_search_name_trgm",
        table_name="place",
        postgresql_using="gin",
        postgresql_ops={"search_name": "gin_trgm_ops"},
    )
    op.drop_geospatial_index(
        "idx_place_location", table_name="place", postgresql_using="gist", column_name="location"
    )
    op.drop_geospatial_table("place")
