"""Rights and attribution supplied alongside the unchanged upload stream."""

from datetime import date
from urllib.parse import parse_qsl

from fastapi import Request

from app.config import Settings
from app.i18n import N_
from app.images import ImageError
from app.models.photo import ImageAsset, ImageKind
from app.rights import CreativeCommons, RightsStatus

KINDS = {
    ImageKind.RESTORED: N_("Restored"),
    ImageKind.COLORIZED: N_("Colorized"),
    ImageKind.PRESENT_DAY: N_("Present-day"),
}
ALTERED = (ImageKind.RESTORED, ImageKind.COLORIZED)
NO_ALTERATIONS = N_(
    "The owner\u2019s permission or the photo\u2019s license does not allow altered versions."
)


def describe_version(request: Request, asset: ImageAsset, settings: Settings) -> None:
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
    else:
        try:
            asset.rights_status = RightsStatus(fields.get("rights_status", ""))
        except ValueError:
            raise ImageError(N_("Choose a rights status.")) from None
    if asset.rights_status == RightsStatus.CREATIVE_COMMONS:
        license_code = fields.get("license", "")
        if not license_code and asset.made_by_project:
            asset.license = settings.derivative_license
        else:
            try:
                asset.license = CreativeCommons(license_code)
            except ValueError:
                raise ImageError(N_("Choose the Creative Commons license.")) from None
