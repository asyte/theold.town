"""The only libvips boundary. Run prepare_image in a worker thread."""

from dataclasses import dataclass
from pathlib import Path

import pyvips

from app.i18n import N_

# Uploads have unique paths. Cached operations can hold temporary files open
# after processing and prevent their removal on Windows.
pyvips.cache_set_max(0)

THUMB_EDGE = 320


class ImageError(ValueError):
    """A message marked for translation at the point of display."""


@dataclass(frozen=True)
class PreparedImage:
    received_width: int
    received_height: int
    width: int
    height: int
    original: Path
    thumb: Path


def _loader(path: Path) -> str:
    """Allow only known raster loaders, before asking libvips to open anything."""
    with path.open("rb") as stream:
        header = stream.read(16)
    if header.startswith(b"\xff\xd8\xff"):
        return "jpegload"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "pngload"
    if header.startswith((b"II*\0", b"MM\0*", b"II+\0", b"MM\0+")):
        return "tiffload"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "webpload"
    if header[4:8] == b"ftyp" and header[8:12] in (
        b"heic",
        b"heix",
        b"hevc",
        b"hevx",
        b"mif1",
        b"msf1",
    ):
        return "heifload"
    raise ImageError(N_("Choose a JPEG, PNG, TIFF or WebP image."))


def prepare_image(path: Path, *, max_pixels: int, edge: int) -> PreparedImage:
    """Read only the header before checking the pixel budget. Write both WebPs
    beside the input in this upload's own temporary directory.
    """
    loader = _loader(path)
    original = path.with_name("original.webp")
    thumb = path.with_name("thumb.webp")
    try:
        header = pyvips.Operation.call(loader, str(path), access="sequential", fail_on="error")
        width, height = header.width, header.height
        del header
        if width * height > max_pixels:
            raise ImageError(N_("This image has too many pixels. Choose a smaller scan."))

        # thumbnail autorotates and uses decoder shrink-on-load when available.
        # Convert using the embedded profile before stripping all metadata.
        image = pyvips.Image.thumbnail(
            str(path), edge, height=edge, size="down", export_profile="srgb", fail_on="error"
        )
        image.webpsave(str(original), Q=94, keep="none")
        small = pyvips.Image.thumbnail(str(original), THUMB_EDGE, height=THUMB_EDGE, size="down")
        small.webpsave(str(thumb), Q=85, keep="none")
        return PreparedImage(width, height, image.width, image.height, original, thumb)
    except pyvips.Error as exc:
        if loader == "heifload":
            raise ImageError(
                N_("This server cannot read this HEIC image. Convert it to JPEG or PNG first.")
            ) from exc
        raise ImageError(N_("This image could not be read. Check the file and try again.")) from exc
