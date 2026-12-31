"""Public rights statements and licenses, independent of private permission to display."""

from enum import StrEnum
from typing import NamedTuple


class CreativeCommons(StrEnum):
    """Keep the version with the license so that links never silently change."""

    CC0 = "CC0"
    BY = "CC-BY-4.0"
    BY_SA = "CC-BY-SA-4.0"
    BY_ND = "CC-BY-ND-4.0"
    BY_NC = "CC-BY-NC-4.0"
    BY_NC_SA = "CC-BY-NC-SA-4.0"
    BY_NC_ND = "CC-BY-NC-ND-4.0"
    BY_3_0 = "CC-BY-3.0"
    BY_SA_3_0 = "CC-BY-SA-3.0"
    BY_ND_3_0 = "CC-BY-ND-3.0"
    BY_NC_3_0 = "CC-BY-NC-3.0"
    BY_NC_SA_3_0 = "CC-BY-NC-SA-3.0"
    BY_NC_ND_3_0 = "CC-BY-NC-ND-3.0"
    BY_2_5 = "CC-BY-2.5"
    BY_SA_2_5 = "CC-BY-SA-2.5"
    BY_ND_2_5 = "CC-BY-ND-2.5"
    BY_NC_2_5 = "CC-BY-NC-2.5"
    BY_NC_SA_2_5 = "CC-BY-NC-SA-2.5"
    BY_NC_ND_2_5 = "CC-BY-NC-ND-2.5"
    BY_2_0 = "CC-BY-2.0"
    BY_SA_2_0 = "CC-BY-SA-2.0"
    BY_ND_2_0 = "CC-BY-ND-2.0"
    BY_NC_2_0 = "CC-BY-NC-2.0"
    BY_NC_SA_2_0 = "CC-BY-NC-SA-2.0"
    BY_NC_ND_2_0 = "CC-BY-NC-ND-2.0"
    BY_1_0 = "CC-BY-1.0"
    BY_SA_1_0 = "CC-BY-SA-1.0"
    BY_ND_1_0 = "CC-BY-ND-1.0"
    BY_NC_1_0 = "CC-BY-NC-1.0"
    BY_NC_SA_1_0 = "CC-BY-NC-SA-1.0"
    BY_NC_ND_1_0 = "CC-BY-NC-ND-1.0"

    @property
    def uri(self) -> str:
        if self is CreativeCommons.CC0:
            return "https://creativecommons.org/publicdomain/zero/1.0/"
        if self is CreativeCommons.BY_NC_ND_1_0:
            return "https://creativecommons.org/licenses/by-nd-nc/1.0/"
        code, version = self.value.removeprefix("CC-").rsplit("-", 1)
        return f"https://creativecommons.org/licenses/{code.lower()}/{version}/"

    @property
    def allows_adaptations(self) -> bool:
        return "ND" not in self.value.split("-")


class RightsStatus(StrEnum):
    PUBLIC_DOMAIN = "public_domain"
    PROBABLY_PUBLIC_DOMAIN = "probably_public_domain"
    CREATIVE_COMMONS = "creative_commons"
    IN_COPYRIGHT_WITH_PERMISSION = "in_copyright_with_permission"
    OWNED_BY_MUNICIPALITY = "owned_by_municipality"
    UNKNOWN = "unknown"


RIGHTS_URIS = {
    RightsStatus.PUBLIC_DOMAIN: "https://creativecommons.org/publicdomain/mark/1.0/",
    RightsStatus.PROBABLY_PUBLIC_DOMAIN: "http://rightsstatements.org/vocab/NKC/1.0/",
    RightsStatus.IN_COPYRIGHT_WITH_PERMISSION: "http://rightsstatements.org/vocab/InC/1.0/",
    RightsStatus.OWNED_BY_MUNICIPALITY: "http://rightsstatements.org/vocab/InC/1.0/",
    RightsStatus.UNKNOWN: "http://rightsstatements.org/vocab/UND/1.0/",
}


class ProjectLicenses(NamedTuple):
    allowed: frozenset[CreativeCommons]
    default: CreativeCommons | None


def project_licenses(
    status: RightsStatus | None,
    original: CreativeCommons | None,
    configured: CreativeCommons = CreativeCommons.CC0,
) -> ProjectLicenses:
    """Licenses for project adaptations. Private permission is checked separately.

    Follow CC's adapter's license chart for BY and BY-NC (retain all elements)
    and https://creativecommons.org/compatible-licenses/ for ShareAlike.
    """
    if status != RightsStatus.CREATIVE_COMMONS or original == CreativeCommons.CC0:
        return ProjectLicenses(frozenset(CreativeCommons), configured)
    if original is None or not original.allows_adaptations:
        return ProjectLicenses(frozenset(), None)

    family, version = original.rsplit("-", 1)
    if family.endswith("-SA"):
        if version == "1.0":
            return ProjectLicenses(frozenset({original}), original)
        allowed = frozenset(
            code
            for code in CreativeCommons
            if code.startswith(family + "-") and float(code.rsplit("-", 1)[1]) >= float(version)
        )
    else:
        allowed = frozenset(code for code in CreativeCommons if code.startswith(family + "-"))
    return ProjectLicenses(allowed, original)
