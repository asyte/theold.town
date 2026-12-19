"""Storage keys (app/storage/keys.py) and choosing the backend (app/storage/__init__.py)."""

import pytest

from app.config import load_settings
from app.storage import get_storage
from app.storage.keys import (
    FOLDERS,
    SITE_NAMESPACE,
    Area,
    InvalidKeyError,
    make_key,
    parse_key,
)
from app.storage.local import LocalStorage
from app.storage.s3 import S3Storage


@pytest.mark.parametrize(
    ("key", "area"),
    [
        ("pontiac/originals/ab12.webp", Area.PRIVATE),
        ("pontiac/thumbs/ab12.webp", Area.PRIVATE),
        ("pontiac/exports/2026-12/bundle.zip", Area.PRIVATE),
        ("pontiac/permissions/letter.pdf", Area.PRIVATE),
        ("pontiac/web/ab12-800.webp", Area.PUBLIC),
        ("pontiac/tiles/basemap-3f2a.pmtiles", Area.PUBLIC),
        ("pontiac/historical-maps/1890/sheet_1.pmtiles", Area.PUBLIC),
        (f"{SITE_NAMESPACE}/tiles/overview.pmtiles", Area.PUBLIC),
    ],
)
def test_the_folder_decides_the_area(key: str, area: Area) -> None:
    parsed = parse_key(key)
    assert parsed.area is area
    assert str(parsed) == key


def test_every_area_has_folders() -> None:
    assert set(FOLDERS.values()) == set(Area)


BAD_KEYS = [
    "",
    "pontiac",
    "pontiac/web",
    "pontiac/web/",
    "/pontiac/web/a.webp",  # absolute
    "pontiac//web/a.webp",
    "pontiac/web//a.webp",
    "pontiac/web/../originals/a.webp",
    "../pontiac/web/a.webp",
    "pontiac/web/./a.webp",
    "pontiac/web/a.webp/..",
    "pontiac/web/a\\b.webp",  # backslash
    "pontiac\\web\\a.webp",
    "C:/web/a.webp",  # drive letter
    "pontiac/web/C:a.webp",
    "pontiac/web/a.webp:stream",  # NTFS alternate data stream
    "pontiac/web/con",  # Windows device names
    "pontiac/web/NUL.txt",
    "pontiac/web/com1.webp",
    "pontiac/web/a.",  # Windows drops a trailing dot
    "pontiac/web/a b.webp",
    "pontiac/web/caf\u00e9.webp",
    "pontiac/web/a\x00.webp",
    "pontiac\n/web/a.webp",
    "pontiac/web/album\n/a.webp",
    "pontiac/web/a.webp\n",
    "Pontiac/web/a.webp",  # namespaces are lowercase
    "-pontiac/web/a.webp",
    ".meta/web/a.webp",
    ".tmp/web/a.webp",
    "_other/web/a.webp",
    "pontiac/secrets/a.webp",  # not a storage folder
    "pontiac/web/" + "a" * 600,
]


@pytest.mark.parametrize("key", BAD_KEYS)
def test_bad_keys_are_refused(key: str) -> None:
    with pytest.raises(InvalidKeyError):
        parse_key(key)


@pytest.mark.parametrize(
    "path",
    ["../hudson/web/a.webp", "../../etc/passwd", "/hudson/web/a.webp", "web/../../hudson/a"],
)
def test_a_relative_key_cannot_leave_its_namespace(path: str) -> None:
    with pytest.raises(InvalidKeyError):
        make_key("pontiac", path)


def test_make_key_joins_namespace_and_path() -> None:
    assert str(make_key("pontiac", "web/a.webp")) == "pontiac/web/a.webp"


def test_storage_backend_is_chosen_by_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(get_storage(load_settings(env_file=None)), LocalStorage)
    for name, value in {
        "STORAGE_BACKEND": "s3",
        "S3_ACCESS_KEY_ID": "id",
        "S3_SECRET_ACCESS_KEY": "secret",
        "S3_PRIVATE_BUCKET": "private",
        "S3_PUBLIC_BUCKET": "public",
        "CDN_BASE_URL": "https://media.example.org/",
    }.items():
        monkeypatch.setenv(name, value)
    settings = load_settings(env_file=None)
    storage = get_storage(settings)
    assert isinstance(storage, S3Storage)
    assert get_storage(settings) is storage
    assert (
        storage.public_url("pontiac/web/a.webp") == "https://media.example.org/pontiac/web/a.webp"
    )
