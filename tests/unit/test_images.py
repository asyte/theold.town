"""Exercise the actual bundled libvips loaders on both CI platforms."""

import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pyvips

from app.config import get_settings
from app.images import ImageError, prepare_image, web_images
from app.images.upload import FileTooLarge, store_original
from app.storage import get_storage


@pytest.mark.parametrize(
    ("suffix", "width", "edge", "expected"),
    [
        ("jpg", 6000, 2400, 2400),
        ("jpg", 1200, 2400, 1200),
        ("tif", 6000, 2400, 2400),
        ("png", 1200, 800, 800),
        ("webp", 1200, 2400, 1200),
    ],
)
def test_scan(tmp_path: Path, suffix: str, width: int, edge: int, expected: int) -> None:
    path = tmp_path / "scan"
    source = pyvips.Image.black(width, width // 4, bands=3)
    source.set_type(pyvips.GValue.gstr_type, "exif-ifd0-Artist", "Test author")
    path.write_bytes(source.write_to_buffer("." + suffix))
    if suffix == "jpg":
        assert pyvips.Image.new_from_file(str(path)).get_typeof("exif-data")
    image = prepare_image(path, max_pixels=20_000_000, edge=edge)
    assert (image.received_width, image.received_height) == (width, width // 4)
    for file, size in ((image.original, expected), (image.thumb, 320)):
        output = pyvips.Image.new_from_file(str(file))
        assert output.get("vips-loader") == "webpload"
        assert (output.width, output.height) == (size, size // 4)
        assert output.interpretation == "srgb"
        assert not any(
            output.get_typeof(field)
            for field in ("exif-data", "xmp-data", "iptc-data", "icc-profile-data", "orientation")
        )


def test_orientation(tmp_path: Path) -> None:
    scan = pyvips.Image.black(600, 300, bands=3)
    scan.set_type(pyvips.GValue.gint_type, "orientation", 6)
    path = tmp_path / "scan"
    path.write_bytes(scan.jpegsave_buffer())
    image = prepare_image(path, max_pixels=200_000, edge=400)
    assert (image.received_width, image.received_height) == (600, 300)
    assert (image.width, image.height) == (200, 400)


def test_web_copies_are_upright_and_anonymous(tmp_path: Path) -> None:
    # Left half white, right half black. Orientation 6 puts white at the top.
    scan = pyvips.Image.black(900, 450, bands=3).draw_rect(
        [255, 255, 255], 0, 0, 450, 450, fill=True
    )
    scan.set_type(pyvips.GValue.gint_type, "orientation", 6)
    scan.set_type(pyvips.GValue.gstr_type, "exif-ifd3-GPSLatitude", "42/1 38/1 0/1")
    scan.set_type(pyvips.GValue.gstr_type, "exif-ifd3-GPSLatitudeRef", "N")
    scan.set_type(pyvips.GValue.gstr_type, "exif-ifd0-Model", "Private camera")
    scan.set_type(pyvips.GValue.blob_type, "xmp-data", b"<x:xmpmeta>Private</x:xmpmeta>")
    jpeg = scan.jpegsave_buffer()
    source = pyvips.Image.new_from_buffer(jpeg, "")
    assert source.get("exif-ifd3-GPSLatitude").startswith("42/1")
    assert source.get("orientation") == 6 and source.get("xmp-data")
    path = tmp_path / "scan"
    path.write_bytes(jpeg)
    private = prepare_image(path, max_pixels=500_000, edge=2400).original.read_bytes()
    for data in (jpeg, private):
        copies = web_images(data)
        assert copies.keys() == {"320", "450", "thumb", "og"}
        for label, encoded in copies.items():
            output = pyvips.Image.new_from_buffer(encoded, "")
            assert output.interpretation == "srgb"
            assert output.get("vips-loader").startswith("jpeg" if label == "og" else "webp")
            assert not any(
                name.startswith(("exif", "xmp", "iptc", "orientation", "icc-profile", "comment"))
                for name in output.get_fields()
            )
            assert b"Private" not in encoded
            if label == "og":
                assert (output.width, output.height) == (1200, 630)
            elif label == "thumb":
                assert (output.width, output.height) == (320, 320)
            else:
                assert (output.width, output.height) == (int(label), 2 * int(label))
            assert output(output.width // 2, output.height // 4)[0] > 240
            assert output(output.width // 2, output.height * 3 // 4)[0] < 15


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [(99, 47, [99]), (640, 960, [320, 640]), (2600, 400, [320, 640, 1024, 1600, 2400])],
)
def test_web_widths(width: int, height: int, expected: list[int]) -> None:
    copies = web_images(pyvips.Image.black(width, height, bands=4).webpsave_buffer())
    assert [int(key) for key in copies if key.isdecimal()] == expected
    for key, data in copies.items():
        image = pyvips.Image.new_from_buffer(data, "")
        if key == "thumb":
            assert image.width == image.height == min(320, width, height)
        elif key != "og":
            assert image.width == int(key) <= width


@pytest.mark.parametrize(
    ("content", "message"),
    [(b"<svg/>", "Choose"), (b"\xff\xd8\xffbad", "could not"), (b"\0\0\0\x18ftypheic", "HEIC")],
)
def test_bad_scan(tmp_path: Path, content: bytes, message: str) -> None:
    path = tmp_path / "scan.jpg"
    path.write_bytes(content)
    with pytest.raises(ImageError, match=message):
        prepare_image(path, max_pixels=100_000, edge=2400)


@pytest.mark.asyncio
async def test_stream_limits_and_cleanup() -> None:
    data = pyvips.Image.black(100, 100).pngsave_buffer()

    async def chunks() -> AsyncIterator[bytes]:
        yield data[:20]
        yield data[20:]

    settings = get_settings()
    files = get_storage(settings).namespace("town")
    settings.max_image_bytes = len(data) - 1
    with pytest.raises(FileTooLarge):
        async with store_original(chunks(), uuid.uuid4(), files, settings):
            pytest.fail("size limit ignored")

    settings.max_image_bytes = len(data)
    with pytest.raises(RuntimeError, match="rollback"):
        async with store_original(chunks(), uuid.uuid4(), files, settings) as asset:
            assert asset.checksum == hashlib.sha256(data).hexdigest()
            assert await files.exists(asset.storage_key)
            assert await files.exists(asset.thumbnail_key)
            raise RuntimeError("rollback")
    assert (await files.size()).total == 0
