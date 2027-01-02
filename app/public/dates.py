"""Inclusive photo dates shared by the public map feed and paginated list."""

from dataclasses import dataclass
from datetime import date
from typing import Annotated

from fastapi import HTTPException, Query
from pydantic import BeforeValidator, Field
from sqlalchemy import ColumnElement, Integer, Nullable, extract, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.hosts import HostedMunicipality
from app.models.photo import GeographicLocation, Photograph


@dataclass(frozen=True)
class PhotoDates:
    start: int | None
    end: int | None
    undated: bool

    @property
    def reversed(self) -> bool:
        return self.start is not None and self.end is not None and self.start > self.end

    def matches(self) -> ColumnElement[bool]:
        if self.reversed:
            raise HTTPException(422, detail="from > to")
        if self.start is None and self.end is None:
            return true() if self.undated else Photograph.date_start.is_not(None)
        overlap: ColumnElement[bool] = true()
        if self.start is not None:
            overlap &= Photograph.date_end >= date(self.start, 1, 1)
        if self.end is not None:
            overlap &= Photograph.date_start <= date(self.end, 12, 31)
        return overlap | Photograph.date_start.is_(None) if self.undated else overlap

    def query(self) -> dict[str, int]:
        """Keep reversed years in the form only, out of navigation links."""
        params = {}
        if not self.reversed:
            if self.start is not None:
                params["from"] = self.start
            if self.end is not None:
                params["to"] = self.end
        if not self.undated:
            params["undated"] = 0
        return params


# A GET form submits an empty string for an open end of the range.
Year = Annotated[int, Field(ge=1, le=9999)]
FormYear = Annotated[Year | None, BeforeValidator(lambda value: None if value == "" else value)]


async def page_dates(
    from_year: Annotated[FormYear, Query(alias="from")] = None,
    to_year: Annotated[FormYear, Query(alias="to")] = None,
    undated: bool = True,
) -> PhotoDates:
    return PhotoDates(from_year, to_year, undated)


@dataclass(frozen=True)
class DateOptions:
    decades: list[int]
    undated: int


async def date_options(db: AsyncSession, town: HostedMunicipality, *, mapped: bool) -> DateOptions:
    """Count before filtering or paging. A long range contributes every decade it spans."""
    start = extract("year", Photograph.date_start).cast(Integer) // 10
    end = extract("year", Photograph.date_end).cast(Integer) // 10
    query = (
        select(Nullable(start), end, func.count())
        .select_from(Photograph)
        .where(Photograph.municipality_id == town.id, Photograph.is_public)
        .group_by(start, end)
    )
    if mapped:
        query = query.join(
            GeographicLocation, GeographicLocation.photograph_id == Photograph.id
        ).where(GeographicLocation.subject.is_not(None))
    decades: set[int] = set()
    undated = 0
    for first, last, count in await db.execute(query):
        if first is None:
            undated = count
        else:
            decades.update(range(first * 10, last * 10 + 1, 10))
    return DateOptions(sorted(decades), undated)
