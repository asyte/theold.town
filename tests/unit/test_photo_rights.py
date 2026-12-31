"""Public rights and the project's permission to make altered versions."""

import pytest

from app.admin.photo_form import LICENSES
from app.config import get_settings
from app.models.photo import (
    ImageAsset,
    ImageKind,
    PermissionBasis,
    PermissionDocument,
    PermissionScope,
    Photograph,
    UsePermission,
    derivatives_allowed,
)
from app.rights import CreativeCommons, RightsStatus, project_licenses


@pytest.mark.parametrize(
    ("basis", "scope", "expected"),
    [
        (PermissionBasis.PUBLIC_DOMAIN, None, True),
        (PermissionBasis.OWNED_BY_MUNICIPALITY, None, True),
        (PermissionBasis.PERMISSION_GRANTED, None, False),
        (PermissionBasis.PERMISSION_GRANTED, PermissionScope.DISPLAY_ONLY, False),
        (PermissionBasis.PERMISSION_GRANTED, PermissionScope.DISPLAY_AND_DERIVATIVES, True),
        (PermissionBasis.UNKNOWN_RISK_ACCEPTED, PermissionScope.DISPLAY_AND_DERIVATIVES, False),
        (PermissionBasis.OPEN_LICENSE, None, False),  # No license identified.
    ],
)
def test_private_basis_never_changes_public_rights(
    basis: PermissionBasis, scope: PermissionScope | None, expected: bool
) -> None:
    photo = Photograph(rights_status=RightsStatus.UNKNOWN)
    assert not derivatives_allowed(photo)
    photo.use_permission = UsePermission(basis=basis, scope=scope)
    assert derivatives_allowed(photo) is expected
    assert photo.rights_uri == "http://rightsstatements.org/vocab/UND/1.0/"


FAMILIES = {
    "BY": ("by", True),
    "BY-SA": ("by-sa", True),
    "BY-ND": ("by-nd", False),
    "BY-NC": ("by-nc", True),
    "BY-NC-SA": ("by-nc-sa", True),
    "BY-NC-ND": ("by-nc-nd", False),
}
VERSIONS = ("4.0", "3.0", "2.5", "2.0", "1.0")


def test_license_choices() -> None:
    assert set(LICENSES) == set(CreativeCommons)
    assert len(LICENSES) == 31
    assert list(LICENSES)[:6] == [f"CC-{family}-4.0" for family in FAMILIES]
    assert LICENSES[CreativeCommons.CC0] == "CC0 1.0"
    assert CreativeCommons.CC0.uri == "https://creativecommons.org/publicdomain/zero/1.0/"
    assert CreativeCommons.CC0.allows_adaptations


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("version", VERSIONS)
def test_license_and_its_uri(family: str, version: str) -> None:
    license = CreativeCommons(f"CC-{family}-{version}")
    path, allowed = FAMILIES[family]
    if family == "BY-NC-ND" and version == "1.0":
        path = "by-nd-nc"
    assert LICENSES[license] == f"CC {family} {version}"
    assert license.allows_adaptations is allowed
    photo = Photograph(
        rights_status=RightsStatus.CREATIVE_COMMONS,
        license=license,
        use_permission=UsePermission(basis=PermissionBasis.OPEN_LICENSE),
    )
    assert photo.rights_uri == f"https://creativecommons.org/licenses/{path}/{version}/"
    assert derivatives_allowed(photo) is allowed
    photo.use_permission.scope = PermissionScope.DISPLAY_ONLY
    assert not derivatives_allowed(photo)


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("version", VERSIONS)
def test_project_licenses(family: str, version: str) -> None:
    original = CreativeCommons(f"CC-{family}-{version}")
    choices = project_licenses(RightsStatus.CREATIVE_COMMONS, original)
    if "ND" in family:
        assert choices.default is None and not choices.allowed
        return
    if family.endswith("-SA"):
        families = (family,)
        versions = ("1.0",) if version == "1.0" else VERSIONS[: VERSIONS.index(version) + 1]
    else:
        families = tuple(FAMILIES) if family == "BY" else ("BY-NC", "BY-NC-SA", "BY-NC-ND")
        versions = VERSIONS
    assert choices.allowed == {f"CC-{f}-{v}" for f in families for v in versions}
    assert choices.default == original
    photo = Photograph(rights_status=RightsStatus.CREATIVE_COMMONS, license=original)
    assert (
        ImageAsset(photo=photo, kind=ImageKind.RESTORED, made_by_project=True).license == original
    )
    with pytest.raises(ValueError, match="incompatible"):
        ImageAsset(
            photo=photo, kind=ImageKind.COLORIZED, made_by_project=True, license=CreativeCommons.CC0
        )


@pytest.mark.parametrize("status", [*RightsStatus, None])
def test_project_configured_license(status: RightsStatus | None) -> None:
    original = CreativeCommons.CC0 if status == RightsStatus.CREATIVE_COMMONS else None
    choices = project_licenses(status, original, CreativeCommons.BY)
    assert choices.default == CreativeCommons.BY and choices.allowed == set(CreativeCommons)
    assert project_licenses(status, original).default == CreativeCommons.CC0


def test_no_derivatives_blocks_a_conflicting_record() -> None:
    photo = Photograph(
        rights_status=RightsStatus.CREATIVE_COMMONS,
        license=CreativeCommons.BY_ND,
        use_permission=UsePermission(
            basis=PermissionBasis.PERMISSION_GRANTED, scope=PermissionScope.DISPLAY_AND_DERIVATIVES
        ),
    )
    assert not derivatives_allowed(photo)


def test_project_license_is_selected_only_for_new_project_versions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ImageAsset(kind=ImageKind.RESTORED, made_by_project=True)
    monkeypatch.setenv("DERIVATIVE_LICENSE", "CC-BY-4.0")
    get_settings.cache_clear()
    second = ImageAsset(kind=ImageKind.COLORIZED, made_by_project=True)
    explicit = ImageAsset(
        kind=ImageKind.RESTORED, made_by_project=True, license=CreativeCommons.BY_SA
    )
    assert first.license is CreativeCommons.CC0
    assert second.license is CreativeCommons.BY
    assert explicit.license is CreativeCommons.BY_SA
    assert ImageAsset(kind=ImageKind.RESTORED).rights_uri is None
    assert Photograph().rights_uri is None


def test_no_shared_placeholder_key_before_document_has_ids() -> None:
    with pytest.raises(ValueError, match="flush"):
        _ = PermissionDocument(filename="letter.pdf").storage_key
