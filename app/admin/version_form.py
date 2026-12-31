"""Rights and attribution supplied alongside the unchanged upload stream."""

from datetime import date
from urllib.parse import parse_qsl

from fastapi import Request

from app.config import Settings
from app.i18n import N_
from app.images import ImageError
from app.models.photo import ImageAsset, ImageKind, Photograph
from app.rights import CreativeCommons, RightsStatus, project_licenses

KINDS = {
    ImageKind.RESTORED: N_("Restored"),
    ImageKind.COLORIZED: N_("Colorized"),
    ImageKind.PRESENT_DAY: N_("Present-day"),
}
NO_ALTERATIONS = N_(
    "The owner\u2019s permission or the photo\u2019s license does not allow altered versions."
)
INCOMPATIBLE_LICENSE = N_("Choose a license compatible with the original photo\u2019s license.")


def describe_version(
    request: Request, asset: ImageAsset, photo: Photograph, settings: Settings
) -> None:
    fields = dict(parse_qsl(request.headers.get("X-Version-Details", "")))
    asset.credit = fields.get("credit", "").strip()
    if not asset.credit or len(asset.credit) > 400 or "\x00" in asset.credit:
        raise ImageError(N_("Enter a credit of up to 400 characters."))
    if asset.kind == ImageKind.PRESENT_DAY:
        try:
            asset.capture_date = date.fromisoformat(fields.get("capture_date", ""))
        except ValueError:
            raise ImageError(N_("Enter a valid capture date.")) from None
    else:
        label = fields.get("label")
        if label not in ("ai", "manual"):
            raise ImageError(N_("Choose whether this version was AI-generated."))
        asset.is_ai_generated = label == "ai"
        asset.made_by_project = fields.get("made_by_project") == "1"

    if asset.made_by_project:
        asset.rights_status = RightsStatus.CREATIVE_COMMONS
        choices = project_licenses(photo.rights_status, photo.license, settings.derivative_license)
        selected = fields.get("license") or choices.default
        if selected not in choices.allowed:
            raise ImageError(INCOMPATIBLE_LICENSE)
        asset.license = CreativeCommons(selected)
        return
    try:
        asset.rights_status = RightsStatus(fields.get("rights_status", ""))
    except ValueError:
        raise ImageError(N_("Choose a rights status.")) from None
    if asset.rights_status == RightsStatus.CREATIVE_COMMONS:
        try:
            asset.license = CreativeCommons(fields.get("license", ""))
        except ValueError:
            raise ImageError(N_("Choose the Creative Commons license.")) from None
