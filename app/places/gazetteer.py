"""Loading the US Census Gazetteer into the `place` table (`theoldtown places import`).

The Census Bureau publishes, every year, free and public-domain lists of every
named place and county subdivision, with an internal point and land area for each
(https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html).
Three national files are read: places, county subdivisions, and counties (for the
county names of subdivisions). Each is a zip holding one pipe-separated UTF-8 text
file with a header row.

What is kept:

- every place, incorporated (city, village, borough...) or census-designated (CDP),
  except the few the Census marks fictitious;
- the county subdivisions that are municipalities in their own right: townships,
  New England and New York towns, Maine plantations and the like
  (`SUBDIVISION_KINDS`). Statistical divisions (CCDs), precincts and the
  subdivisions that only repeat a place are left out.

Loading replaces the whole table in the caller's transaction, so running it again,
or with next year's files, leaves exactly the new list. About 50,000 rows.
"""

import csv
import unicodedata
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from geoalchemy2 import WKTElement
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SRID
from app.models.place import (
    KIND_MAX_LENGTH,
    PLACE_NAME_MAX_LENGTH,
    STATE_NAMES,
    TRIGRAM_INDEX,
    Place,
    PlaceLevel,
)

GAZETTEER_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer"
USER_AGENT = "TheOldTown (+https://theold.town)"
YEARS_BACK = 3
"""How many years before this one `newest_year` looks for files."""

# The national files, by what they hold: the name in `{year}_Gaz_{name}_national.zip`.
PLACES, SUBDIVISIONS, COUNTIES = "place", "cousubs", "counties"
FILES = (PLACES, SUBDIVISIONS, COUNTIES)

_COUNTY_COLUMNS = frozenset({"GEOID", "NAME"})
_PLACE_COLUMNS = _COUNTY_COLUMNS | {
    "USPS",
    "FUNCSTAT",
    "ANSICODE",
    "ALAND",
    "INTPTLAT",
    "INTPTLONG",
}
# Source for error messages, required columns and number of digits in the GEOID.
_FILE_FORMATS = {
    PLACES: ("the places file", _PLACE_COLUMNS, 7),
    SUBDIVISIONS: ("the county subdivisions file", _PLACE_COLUMNS, 10),
    COUNTIES: ("the counties file", _COUNTY_COLUMNS, 5),
}

SUBDIVISION_KINDS = frozenset(
    {"township", "charter township", "town", "plantation", "gore", "grant", "purchase", "location"}
)
"""County subdivisions kept: those that are municipalities, by their kind."""

# Functional status codes: F fictitious (a placeholder, or a subdivision repeating a
# place), S statistical (no government: CCDs, unorganized territories).
_SKIPPED_PLACE_STATUS = frozenset({"F"})
_SKIPPED_SUBDIVISION_STATUS = frozenset({"F", "S"})
# Kinds written in capitals or with a bracket, which still end a name.
_KIND_WORDS = frozenset({"CDP", "CCD", "UT", "(balance)"})
_INSERT_BATCH = 5000


class GazetteerError(Exception):
    """The files could not be found, downloaded or read. The message says why."""


def file_url(base_url: str, year: int, name: str) -> str:
    return f"{base_url}/{year}_Gazetteer/{year}_Gaz_{name}_national.zip"


async def newest_year(client: httpx.AsyncClient, base_url: str, today: date) -> int:
    """The latest year whose places file is published, looking back from `today`'s
    year (the files of year N come out during year N)."""
    for year in range(today.year, today.year - YEARS_BACK - 1, -1):
        try:
            response = await client.head(file_url(base_url, year, PLACES))
        except httpx.HTTPError as exc:
            raise GazetteerError(f"could not reach {base_url}: {exc}") from exc
        if response.status_code == 200:
            return year
    raise GazetteerError(
        f"no Gazetteer files for {today.year - YEARS_BACK} to {today.year} at {base_url}"
    )


async def download(
    client: httpx.AsyncClient, base_url: str, year: int, folder: Path
) -> dict[str, Path]:
    """Download the year's three files into `folder`; their paths, by `FILES` name."""
    paths: dict[str, Path] = {}
    for name in FILES:
        url = file_url(base_url, year, name)
        try:
            response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise GazetteerError(f"could not download {url}: {exc}") from exc
        path = folder / url.rsplit("/", 1)[1]
        path.write_bytes(response.content)
        paths[name] = path
    return paths


def find_files(folder: Path) -> dict[str, Path]:
    """Find the newest year with all three national files, zipped or unpacked."""
    by_year: dict[str, dict[str, Path]] = {}
    year_pattern = "[0-9]" * 4
    for name in FILES:
        for suffix in ("zip", "txt"):
            for path in folder.glob(f"{year_pattern}_Gaz_{name}_national.{suffix}"):
                if path.is_file():
                    paths = by_year.setdefault(path.name[:4], {})
                    paths.setdefault(name, path)  # Prefer a ZIP within the same year.

    for year in sorted(by_year, reverse=True):
        if len(by_year[year]) == len(FILES):
            return by_year[year]
    raise GazetteerError(
        f"no complete Gazetteer year in {folder}. Supply the national place, cousubs and "
        "counties files for the same year (.zip or .txt)."
    )


def read_lines(path: Path) -> list[str]:
    """The text of a Gazetteer file: a `.txt`, or the one `.txt` in a zip."""
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                members = [n for n in archive.namelist() if n.lower().endswith(".txt")]
                if len(members) != 1:
                    raise GazetteerError(f"{path} should hold one .txt file")
                data = archive.read(members[0])
        else:
            data = path.read_bytes()
        return data.decode("utf-8-sig").splitlines()
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError) as exc:
        raise GazetteerError(f"could not read {path}: {exc}") from exc


def _rows(lines: Iterable[str], file: str) -> Iterator[dict[str, str]]:
    source, required, geoid_length = _FILE_FORMATS[file]
    reader = csv.reader(lines, delimiter="|")
    try:
        header = [column.strip() for column in next(reader)]
    except StopIteration:
        raise GazetteerError(f"{source} is empty") from None
    missing = required.difference(header)
    if missing:
        raise GazetteerError(f"{source} is missing required columns: {', '.join(sorted(missing))}")
    for line_number, values in enumerate(reader, start=2):
        if not values:
            continue
        if len(values) != len(header):
            raise GazetteerError(f"{source}, line {line_number}: expected {len(header)} columns")
        row = {key: value.strip() for key, value in zip(header, values, strict=True)}
        geoid = row["GEOID"]
        if not geoid:
            raise GazetteerError(f"{source}, line {line_number}: missing GEOID")
        if len(geoid) != geoid_length or not geoid.isascii() or not geoid.isdigit():
            raise GazetteerError(
                f"{source}, line {line_number}: GEOID must have {geoid_length} ASCII digits"
            )
        if not row["NAME"]:
            raise GazetteerError(f"{source}, line {line_number}: missing NAME for GEOID {geoid}")
        yield row


def split_kind(full_name: str) -> tuple[str, str]:
    """A Census name and its kind: "Pontiac city" is ("Pontiac", "city"), "Lake in
    the Hills village" ("Lake in the Hills", "village"), "Bloomfield charter township"
    ("Bloomfield", "charter township"), "Coeur d'Alene city" ("Coeur d'Alene",
    "city"). The kind is the trailing words written all in lowercase (or CDP), as the
    Census adds them; "(balance)" is dropped."""
    words = full_name.split()
    cut = len(words)
    while cut > 1 and (words[cut - 1].islower() or words[cut - 1] in _KIND_WORDS):
        cut -= 1
    kind_words = [word for word in words[cut:] if word != "(balance)"]
    return " ".join(words[:cut]), " ".join(kind_words)


def fold(text: str) -> str:
    """`text` for searching: lowercase, accents removed ("Cañon City" to "canon city")."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def parse_counties(lines: Iterable[str]) -> dict[str, str]:
    """County names by their 5-digit GEOID."""
    rows = _rows(lines, COUNTIES)
    return {row["GEOID"]: row["NAME"] for row in rows}


def _row(
    row: dict[str, str], level: PlaceLevel, name: str, kind: str, county: str
) -> dict[str, Any]:
    try:
        lat, lon = float(row["INTPTLAT"]), float(row["INTPTLONG"])
        land_area = int(row["ALAND"])
    except ValueError as exc:
        raise GazetteerError(f"GEOID {row.get('GEOID')}: {exc}") from exc
    return {
        "geoid": row["GEOID"],
        "level": level,
        "name": name[:PLACE_NAME_MAX_LENGTH],
        "kind": kind[:KIND_MAX_LENGTH],
        "county": county[:PLACE_NAME_MAX_LENGTH],
        "state": row["USPS"],
        "search_name": fold(name)[:PLACE_NAME_MAX_LENGTH],
        "location": WKTElement(f"POINT({lon} {lat})", srid=SRID),
        "land_area": land_area,
    }


def parse_places(lines: Iterable[str]) -> list[dict[str, Any]]:
    """The places to keep, as `place` rows."""
    found = []
    for row in _rows(lines, PLACES):
        if row["FUNCSTAT"] in _SKIPPED_PLACE_STATUS or row["USPS"] not in STATE_NAMES:
            continue
        name, kind = split_kind(row["NAME"])
        found.append(_row(row, PlaceLevel.PLACE, name, kind, ""))
    return found


def parse_subdivisions(
    lines: Iterable[str], counties: dict[str, str], place_codes: set[str]
) -> list[dict[str, Any]]:
    """The county subdivisions to keep, as `place` rows. `place_codes` are the
    places' ANSI codes: a subdivision with one of them repeats that place."""
    found = []
    for row in _rows(lines, SUBDIVISIONS):
        if (
            row["FUNCSTAT"] in _SKIPPED_SUBDIVISION_STATUS
            or row["USPS"] not in STATE_NAMES
            or row["ANSICODE"] in place_codes
        ):
            continue
        name, kind = split_kind(row["NAME"])
        if kind not in SUBDIVISION_KINDS:
            continue
        county_code = row["GEOID"][:5]
        county = counties.get(county_code)
        if not county:
            raise GazetteerError(
                f"the counties file has no name for county {county_code} "
                f"required by subdivision {row['GEOID']}"
            )
        found.append(_row(row, PlaceLevel.COUNTY_SUBDIVISION, name, kind, county))
    return found


@dataclass(frozen=True)
class ImportResult:
    places: int
    subdivisions: int


def parse(paths: dict[str, Path]) -> list[dict[str, Any]]:
    """Every row to load from the three files (`download` or `find_files`)."""
    place_lines = read_lines(paths[PLACES])
    places = parse_places(place_lines)
    if not places:
        raise GazetteerError("the places file holds no places")
    place_codes = {row["ANSICODE"] for row in _rows(place_lines, PLACES)}
    counties = parse_counties(read_lines(paths[COUNTIES]))
    if not counties:
        raise GazetteerError("the counties file holds no counties")
    subdivisions = parse_subdivisions(read_lines(paths[SUBDIVISIONS]), counties, place_codes)
    if not subdivisions:
        raise GazetteerError("the county subdivisions file holds no eligible municipalities")
    return places + subdivisions


async def load(db: AsyncSession, rows: list[dict[str, Any]]) -> ImportResult:
    """Replace the `place` table with `rows`, in the caller's transaction (the
    caller commits)."""
    await db.execute(delete(Place))
    for start in range(0, len(rows), _INSERT_BATCH):
        await db.execute(insert(Place), rows[start : start + _INSERT_BATCH])
    # A bulk load leaves the trigram index's new entries in its pending list, and
    # the planner then prefers reading the whole table (20 times slower): merge them
    # and refresh the statistics. Both work inside the transaction.
    await db.execute(select(func.gin_clean_pending_list(text(f"'{TRIGRAM_INDEX}'::regclass"))))
    await db.execute(text("ANALYZE place"))
    subdivisions = sum(1 for row in rows if row["level"] is PlaceLevel.COUNTY_SUBDIVISION)
    return ImportResult(places=len(rows) - subdivisions, subdivisions=subdivisions)
