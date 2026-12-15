"""US places from the Census Gazetteer: the local list a new municipality is picked
from (M1.037), and later the homepage's town search (M5.013).

One row per incorporated place or census-designated place (the Places Gazetteer)
and per township or New England town (the County Subdivisions Gazetteer). Loaded by
`theoldtown places import` (`app/places/gazetteer.py`), which replaces the whole
table each time; nothing else writes it.

- `geoid`: the Census GEOID, 7 digits for a place (state + place), 10 for a county
  subdivision (state + county + subdivision). TIGERweb finds the outline by it.
- `name`: without its kind (`Pontiac`); `kind` is the Census's own word for it
  (`city`, `village`, `CDP`, `township`, `charter township`...), in English.
- `county`: the county of a subdivision (`Livingston County`); empty for a place,
  which may span counties.
- `state`: the USPS code (`MI`); `STATE_NAMES` has its name.
- `search_name`: `name` lowercased without accents, which the trigram index
  searches (`app/places/search.py`).
- `location`: the Census's internal point, inside the place.
- `land_area`: in square metres.
"""

import enum

from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import BigInteger, Enum, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import SRID, Base

GEOID_MAX_LENGTH = 10
PLACE_NAME_MAX_LENGTH = 120
KIND_MAX_LENGTH = 60
TRIGRAM_INDEX = "ix_place_search_name_trgm"

STATE_NAMES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "PR": "Puerto Rico",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
"""The states the Gazetteer covers, by USPS code: the 50, DC and Puerto Rico."""


class PlaceLevel(enum.StrEnum):
    PLACE = "place"
    COUNTY_SUBDIVISION = "county_subdivision"


class Place(Base):
    __tablename__ = "place"
    __table_args__ = (
        Index(
            TRIGRAM_INDEX,
            "search_name",
            postgresql_using="gin",
            postgresql_ops={"search_name": "gin_trgm_ops"},
        ),
    )

    geoid: Mapped[str] = mapped_column(String(GEOID_MAX_LENGTH), primary_key=True)
    level: Mapped[PlaceLevel] = mapped_column(
        Enum(
            PlaceLevel,
            native_enum=False,
            length=20,
            values_callable=lambda kind: [member.value for member in kind],
        )
    )
    name: Mapped[str] = mapped_column(String(PLACE_NAME_MAX_LENGTH))
    kind: Mapped[str] = mapped_column(String(KIND_MAX_LENGTH))
    county: Mapped[str] = mapped_column(String(PLACE_NAME_MAX_LENGTH))
    state: Mapped[str] = mapped_column(String(2))
    search_name: Mapped[str] = mapped_column(String(PLACE_NAME_MAX_LENGTH))
    location: Mapped[WKBElement] = mapped_column(Geometry("POINT", srid=SRID))
    land_area: Mapped[int] = mapped_column(BigInteger)

    @property
    def state_name(self) -> str:
        return STATE_NAMES.get(self.state, self.state)

    @property
    def label(self) -> str:
        """How the place is offered: "Pontiac, Michigan (city)", or for a county
        subdivision "Pontiac Township, Livingston County, Illinois". A place the
        Census gives no kind ("Carson City") has none in brackets."""
        if self.level is PlaceLevel.COUNTY_SUBDIVISION:
            return f"{self.name} {self.kind.title()}, {self.county}, {self.state_name}"
        if not self.kind:
            return f"{self.name}, {self.state_name}"
        return f"{self.name}, {self.state_name} ({self.kind})"

    def __repr__(self) -> str:
        return f"<Place {self.geoid} {self.label}>"
