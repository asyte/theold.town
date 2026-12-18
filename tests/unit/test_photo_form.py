"""Archival source links in the draft editor."""

import pytest

from app.admin.photo_form import validate


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://localhost:8080/catalog/12?year=1902",
        "https://bibliothèque.example.org/items/12%20A",
        "https://catalog-2.example.org./",
        "http://192.0.2.1:65535/1902",
        "https://[2001:db8::1]:443/1902",
    ],
)
def test_valid_source_url(url: str) -> None:
    errors: dict[str, str] = {}
    validate({"source": "new", "source_name": "Library", "source_url": url}, errors)
    assert not errors


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.org/1902",
        "https:///1902",
        "https://town\tlibrary.example.org",
        "https://archive..org",
        "https://-archive.org",
        "https://archive_.org",
        "https://example.org:0",
        "http://[2001:db8::1",
        "http://192.0.2.999",
    ],
)
def test_invalid_source_url(url: str) -> None:
    errors: dict[str, str] = {}
    validate({"source": "new", "source_name": "Library", "source_url": url}, errors)
    assert errors.keys() == {"source_url"}
