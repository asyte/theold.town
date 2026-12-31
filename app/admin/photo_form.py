"""Draft metadata fields and inclusive historical dates."""

import calendar
import re
from datetime import date

from fastapi import Request
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from app.i18n import N_, gettext
from app.models.photo import (
    DatePrecision,
    PermissionBasis,
    PermissionScope,
    Photograph,
    SubjectStatus,
)
from app.rights import CreativeCommons, RightsStatus

PHOTO_FIELDS = (
    "title",
    "text",
    "alt_text",
    "historical_address",
    "current_address",
    "photographer",
    "rights_holder",
    "rights_note",
    "credit",
)
SOURCE_FIELDS = ("name", "collection", "identifier", "url", "attribution", "notes")
PERMISSION_FIELDS = ("basis", "granted_by", "granted_on", "scope", "notes")

DATES = {
    "unknown": N_("Unknown"),
    "day": N_("Exact date"),
    "month": N_("Month"),
    "year": N_("Year"),
    "decade": N_("Decade"),
    "range": N_("Range"),
}
SUBJECT_STATUSES = {
    SubjectStatus.UNKNOWN: N_("Unknown"),
    SubjectStatus.STANDING: N_("Standing"),
    SubjectStatus.ALTERED: N_("Altered"),
    SubjectStatus.GONE: N_("Gone"),
}
RIGHTS = {
    RightsStatus.PUBLIC_DOMAIN: N_("Public domain"),
    RightsStatus.PROBABLY_PUBLIC_DOMAIN: N_("Probably public domain"),
    RightsStatus.CREATIVE_COMMONS: N_("Creative Commons"),
    RightsStatus.IN_COPYRIGHT_WITH_PERMISSION: N_("In copyright with permission"),
    RightsStatus.OWNED_BY_MUNICIPALITY: N_("Owned by the municipality"),
    RightsStatus.UNKNOWN: N_("Unknown"),
}
# Offer current licenses first, then earlier versions newest to oldest.
LICENSES = {
    CreativeCommons.BY: N_("CC BY 4.0"),
    CreativeCommons.BY_SA: N_("CC BY-SA 4.0"),
    CreativeCommons.BY_ND: N_("CC BY-ND 4.0"),
    CreativeCommons.BY_NC: N_("CC BY-NC 4.0"),
    CreativeCommons.BY_NC_SA: N_("CC BY-NC-SA 4.0"),
    CreativeCommons.BY_NC_ND: N_("CC BY-NC-ND 4.0"),
    CreativeCommons.CC0: N_("CC0 1.0"),
    CreativeCommons.BY_3_0: N_("CC BY 3.0"),
    CreativeCommons.BY_SA_3_0: N_("CC BY-SA 3.0"),
    CreativeCommons.BY_ND_3_0: N_("CC BY-ND 3.0"),
    CreativeCommons.BY_NC_3_0: N_("CC BY-NC 3.0"),
    CreativeCommons.BY_NC_SA_3_0: N_("CC BY-NC-SA 3.0"),
    CreativeCommons.BY_NC_ND_3_0: N_("CC BY-NC-ND 3.0"),
    CreativeCommons.BY_2_5: N_("CC BY 2.5"),
    CreativeCommons.BY_SA_2_5: N_("CC BY-SA 2.5"),
    CreativeCommons.BY_ND_2_5: N_("CC BY-ND 2.5"),
    CreativeCommons.BY_NC_2_5: N_("CC BY-NC 2.5"),
    CreativeCommons.BY_NC_SA_2_5: N_("CC BY-NC-SA 2.5"),
    CreativeCommons.BY_NC_ND_2_5: N_("CC BY-NC-ND 2.5"),
    CreativeCommons.BY_2_0: N_("CC BY 2.0"),
    CreativeCommons.BY_SA_2_0: N_("CC BY-SA 2.0"),
    CreativeCommons.BY_ND_2_0: N_("CC BY-ND 2.0"),
    CreativeCommons.BY_NC_2_0: N_("CC BY-NC 2.0"),
    CreativeCommons.BY_NC_SA_2_0: N_("CC BY-NC-SA 2.0"),
    CreativeCommons.BY_NC_ND_2_0: N_("CC BY-NC-ND 2.0"),
    CreativeCommons.BY_1_0: N_("CC BY 1.0"),
    CreativeCommons.BY_SA_1_0: N_("CC BY-SA 1.0"),
    CreativeCommons.BY_ND_1_0: N_("CC BY-ND 1.0"),
    CreativeCommons.BY_NC_1_0: N_("CC BY-NC 1.0"),
    CreativeCommons.BY_NC_SA_1_0: N_("CC BY-NC-SA 1.0"),
    CreativeCommons.BY_NC_ND_1_0: N_("CC BY-NC-ND 1.0"),
}
BASES = {
    PermissionBasis.PUBLIC_DOMAIN: N_("Public domain"),
    PermissionBasis.OPEN_LICENSE: N_("Open license"),
    PermissionBasis.PERMISSION_GRANTED: N_("Permission granted"),
    PermissionBasis.OWNED_BY_MUNICIPALITY: N_("Owned by the municipality"),
    PermissionBasis.UNKNOWN_RISK_ACCEPTED: N_("Unknown, risk accepted"),
}
SCOPES = {
    PermissionScope.DISPLAY_ONLY: N_("Display only"),
    PermissionScope.DISPLAY_AND_DERIVATIVES: N_("Display and altered versions"),
}


def license_options(request: Request) -> dict[str, str]:
    _ = gettext(request)
    return {code.value: _(label) for code, label in LICENSES.items()}


def _unit(value: str) -> tuple[date, date, DatePrecision]:
    """Expand a single YYYY-MM-DD, YYYY-MM, YYYY or YYY0s."""
    if re.fullmatch(r"[0-9]{3}0s", value):
        year = int(value[:4])
        return date(year, 1, 1), date(year + 9, 12, 31), DatePrecision.DECADE
    if re.fullmatch(r"[0-9]{4}", value):
        return date(int(value), 1, 1), date(int(value), 12, 31), DatePrecision.YEAR
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        first = date.fromisoformat(value + "-01")
        last = calendar.monthrange(first.year, first.month)[1]
        return first, first.replace(day=last), DatePrecision.MONTH
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        day = date.fromisoformat(value)
        return day, day, DatePrecision.DAY
    raise ValueError


def _display(day: date, precision: DatePrecision) -> str:
    if precision == DatePrecision.DECADE:
        return day.isoformat()[:3] + "0s"
    return day.isoformat()[: {DatePrecision.MONTH: 7, DatePrecision.YEAR: 4}.get(precision, 10)]


def date_label(request: Request, photo: Photograph) -> str:
    """Keep the recorded precision, including for estimates and ranges."""
    _ = gettext(request)
    if not photo.date_start or not photo.date_end:
        return _("Unknown")
    first = _display(photo.date_start, photo.date_precision)
    last = _display(photo.date_end, photo.date_precision)
    label = first if first == last else _("%(start)s\u2013%(end)s") % {"start": first, "end": last}
    return _("About %(date)s") % {"date": label} if photo.date_is_estimate else label


def initial_values(photo: Photograph) -> dict[str, str]:
    values = {key: getattr(photo, key) or "" for key in PHOTO_FIELDS}
    values.update(
        municipality_id=str(photo.municipality_id),
        subject_status=photo.subject_status,
        source=str(photo.archival_source_id or ""),
        rights_status=photo.rights_status or "",
        license=photo.license or "",
        date_mode=photo.date_precision,
        date_is_estimate="1" if photo.date_is_estimate else "",
    )
    if photo.date_start and photo.date_end:
        first = _display(photo.date_start, photo.date_precision)
        last = _display(photo.date_end, photo.date_precision)
        values["date_start"] = first
        if first != last:
            values.update(date_mode="range", date_end=last)
    if permission := photo.use_permission:
        for key in PERMISSION_FIELDS:
            values[key] = str(getattr(permission, key) or "")
    return values


def parse_date(
    values: dict[str, str], errors: dict[str, str]
) -> tuple[date | None, date | None, DatePrecision]:
    mode = values["date_mode"]
    if mode != "unknown":
        try:
            first, last, precision = _unit(values.get("date_start", ""))
            if mode == "range":
                try:
                    _, end, unit = _unit(values.get("date_end", ""))
                except ValueError:
                    errors["date_end"] = N_("Enter a valid end date.")
                else:
                    if unit != precision:
                        errors["date_end"] = N_("Use the same date format for both ends.")
                    elif end < first:
                        errors["date_end"] = N_("The end must be on or after the start.")
                    else:
                        return first, end, precision
            elif mode == precision:
                return first, last, precision
            else:
                raise ValueError
        except ValueError:
            errors["date_start"] = N_("Enter a valid date in the selected format.")
    return None, None, DatePrecision.UNKNOWN


_SOURCE_URL = TypeAdapter(AnyHttpUrl)
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _valid_source_url(url: str) -> bool:
    try:
        parsed = _SOURCE_URL.validate_python(url, strict=True)
    except ValidationError:
        return False
    host = parsed.host
    if not host or parsed.port == 0:
        return False
    # The parser validates bracketed IPv6 and converts international names to ASCII,
    # but also accepts empty labels and characters that are invalid in DNS hostnames.
    if host.startswith("["):
        return True
    host = host.removesuffix(".")
    return len(host) <= 253 and all(_HOST_LABEL.fullmatch(label) for label in host.split("."))


def validate(values: dict[str, str], errors: dict[str, str]) -> None:
    if "subject_status" in values and values["subject_status"] not in SUBJECT_STATUSES:
        errors["subject_status"] = N_("Choose one of the listed options.")
    for key, choices in (
        ("rights_status", RIGHTS),
        ("basis", BASES),
        ("scope", SCOPES),
    ):
        if values.get(key) and values[key] not in choices:
            errors[key] = N_("Choose one of the listed options.")
    if (
        values.get("rights_status") == RightsStatus.CREATIVE_COMMONS
        and values.get("license") not in CreativeCommons
    ):
        errors["license"] = N_("Choose the Creative Commons license.")
    if granted := values.get("granted_on"):
        try:
            if _unit(granted)[2] != DatePrecision.DAY:
                raise ValueError
        except ValueError:
            errors["granted_on"] = N_("Enter a valid permission date.")
    if values.get("source") == "new":
        if not values.get("source_name"):
            errors["source_name"] = N_("Enter the name of the new source.")
        url = values.get("source_url")
        if url and not _valid_source_url(url):
            errors["source_url"] = N_("Enter a full web address starting with https:// or http://.")
