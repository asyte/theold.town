"""Add municipality address points and streets

Revision ID: c79991219d46
Revises: b74c863c5871
Create Date: 2026-12-30 00:27:40.991157
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry

revision: str = "c79991219d46"
down_revision: str | Sequence[str] | None = "b74c863c5871"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_geospatial_table(
        "address_points",
        sa.Column("municipality_id", sa.Uuid(), nullable=False),
        sa.Column("osm_type", sa.String(), nullable=False),
        sa.Column("osm_id", sa.BigInteger(), nullable=False),
        sa.Column("house_number", sa.String(), nullable=False),
        sa.Column("street", sa.String(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["municipality_id"],
            ["municipality.id"],
            name=op.f("fk_address_points_municipality_id_municipality"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "municipality_id", "osm_type", "osm_id", name=op.f("pk_address_points")
        ),
    )
    op.create_geospatial_index(
        "idx_address_points_location",
        "address_points",
        ["location"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )
    op.create_geospatial_table(
        "streets",
        sa.Column("municipality_id", sa.Uuid(), nullable=False),
        sa.Column("osm_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("old_name", sa.String(), nullable=True),
        sa.Column("alt_name", sa.String(), nullable=True),
        sa.Column(
            "geometry",
            Geometry(
                geometry_type="MULTILINESTRING",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["municipality_id"],
            ["municipality.id"],
            name=op.f("fk_streets_municipality_id_municipality"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("municipality_id", "osm_id", name=op.f("pk_streets")),
    )
    op.create_geospatial_index(
        "idx_streets_geometry",
        "streets",
        ["geometry"],
        unique=False,
        postgresql_using="gist",
        postgresql_ops={},
    )


def downgrade() -> None:
    op.drop_geospatial_index(
        "idx_streets_geometry",
        table_name="streets",
        postgresql_using="gist",
        column_name="geometry",
    )
    op.drop_geospatial_table("streets")
    op.drop_geospatial_index(
        "idx_address_points_location",
        table_name="address_points",
        postgresql_using="gist",
        column_name="location",
    )
    op.drop_geospatial_table("address_points")
