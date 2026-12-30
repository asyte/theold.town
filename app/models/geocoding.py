"""Local OpenStreetMap data, replaced one municipality at a time."""

import uuid

from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db import SRID, Base


class AddressPoint(Base):
    """An address node or the centroid of a building way or multipolygon relation."""

    __tablename__ = "address_points"

    municipality_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("municipality.id", ondelete="CASCADE"), primary_key=True
    )
    # Nodes, ways and relations have independent ID spaces.
    osm_type: Mapped[str] = mapped_column(primary_key=True)
    osm_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    house_number: Mapped[str]
    street: Mapped[str]
    location: Mapped[WKBElement] = mapped_column(Geometry("POINT", srid=SRID))


class Street(Base):
    """One named highway way, possibly split by holes or separate tile areas."""

    __tablename__ = "streets"

    municipality_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("municipality.id", ondelete="CASCADE"), primary_key=True
    )
    osm_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str]
    old_name: Mapped[str | None]
    alt_name: Mapped[str | None]
    geometry: Mapped[WKBElement] = mapped_column(Geometry("MULTILINESTRING", srid=SRID))
