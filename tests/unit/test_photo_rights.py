"""Public rights and the project's permission to make altered versions."""

import pytest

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
from app.rights import CreativeCommons, RightsStatus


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


@pytest.mark.parametrize(
    ("license", "path", "allowed"),
    [
        (CreativeCommons.CC0, "publicdomain/zero/1.0/", True),
        (CreativeCommons.BY, "licenses/by/4.0/", True),
        (CreativeCommons.BY_SA, "licenses/by-sa/4.0/", True),
        (CreativeCommons.BY_NC, "licenses/by-nc/4.0/", True),
        (CreativeCommons.BY_NC_SA, "licenses/by-nc-sa/4.0/", True),
        (CreativeCommons.BY_ND, "licenses/by-nd/4.0/", False),
        (CreativeCommons.BY_NC_ND, "licenses/by-nc-nd/4.0/", False),
    ],
)
def test_license_and_its_uri(license: CreativeCommons, path: str, allowed: bool) -> None:
    photo = Photograph(
        rights_status=RightsStatus.CREATIVE_COMMONS,
        license=license,
        use_permission=UsePermission(basis=PermissionBasis.OPEN_LICENSE),
    )
    assert photo.rights_uri == f"https://creativecommons.org/{path}"
    assert derivatives_allowed(photo) is allowed
    photo.use_permission.scope = PermissionScope.DISPLAY_ONLY
    assert not derivatives_allowed(photo)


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
