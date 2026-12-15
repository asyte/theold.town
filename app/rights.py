"""Public rights statements and licenses, independent of private permission to display."""

from enum import StrEnum


class CreativeCommons(StrEnum):
    """Keep the version with the license so that links never silently change."""

    CC0 = "CC0"
    BY = "CC-BY-4.0"
    BY_SA = "CC-BY-SA-4.0"
    BY_ND = "CC-BY-ND-4.0"
    BY_NC = "CC-BY-NC-4.0"
    BY_NC_SA = "CC-BY-NC-SA-4.0"
    BY_NC_ND = "CC-BY-NC-ND-4.0"

    @property
    def uri(self) -> str:
        if self is CreativeCommons.CC0:
            return "https://creativecommons.org/publicdomain/zero/1.0/"
        code, version = self.value.removeprefix("CC-").rsplit("-", 1)
        return f"https://creativecommons.org/licenses/{code.lower()}/{version}/"

    @property
    def allows_adaptations(self) -> bool:
        return self not in (CreativeCommons.BY_ND, CreativeCommons.BY_NC_ND)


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
