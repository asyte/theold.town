"""Storage keys: what a key may look like, and which area (private or public) it is in.

A key is `{namespace}/{folder}/{name...}`, with `/` between parts on every system:

- `namespace` is a municipality's storage key (M1.022), or `_site` for files that
  belong to the whole site (the overview basemap, M1.025). New municipalities
  avoid Windows device names. Older namespaces stay readable on Linux and S3.
- `folder` says what the file is, and so which area it lives in (`FOLDERS`).
- the rest is one or more names of letters, digits, `.`, `_` and `-`.

Anything else is refused with `InvalidKeyError` before any storage is touched:
`..` and `.`, empty parts (so no leading `/`), backslashes, drive letters and other
colons, device names (`NUL`, `COM1`) within a folder, and names ending in a dot. So a key
can never point outside its area's root, or from one namespace into another.
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class Area(StrEnum):
    """Where a file lives. Public files are served to anyone (through the CDN in
    production); private files only through a signed URL or an admin route."""

    PRIVATE = "private"
    PUBLIC = "public"


FOLDERS: dict[str, Area] = {
    # Private bucket.
    "originals": Area.PRIVATE,  # stored images (scaled down on upload, M1.030)
    "thumbs": Area.PRIVATE,  # admin thumbnails
    "exports": Area.PRIVATE,  # export bundles (M5.018)
    "permissions": Area.PRIVATE,  # permission documents (M1.029)
    # Public bucket, behind the CDN.
    "web": Area.PUBLIC,  # web copies (M1.031)
    "tiles": Area.PUBLIC,  # basemap PMTiles (M1.027)
    "historical-maps": Area.PUBLIC,  # historical map tiles (M4.008)
}
"""Every folder a namespace has, and its area. A new kind of file needs a line here."""

SITE_NAMESPACE = "_site"
"""The namespace for files of the whole site rather than one municipality."""

MAX_KEY_LENGTH = 512

_NAMESPACE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_NAME = re.compile(r"[A-Za-z0-9._-]{1,255}")
WINDOWS_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul"} | {f"com{n}" for n in range(10)} | {f"lpt{n}" for n in range(10)}
)


class InvalidKeyError(ValueError):
    """A key or namespace that does not follow the layout above."""


def check_namespace(namespace: str) -> str:
    """Return `namespace` if it is a valid namespace, else raise `InvalidKeyError`."""
    if namespace != SITE_NAMESPACE and not _NAMESPACE.fullmatch(namespace):
        raise InvalidKeyError(
            f"namespace {namespace!r} must be lowercase letters, digits and hyphens"
        )
    return namespace


def _check_name(name: str) -> None:
    if not _NAME.fullmatch(name) or name in (".", "..") or name.endswith("."):
        raise InvalidKeyError(f"{name!r} is not allowed in a storage key")
    if name.split(".")[0].lower() in WINDOWS_DEVICE_NAMES:
        raise InvalidKeyError(f"{name!r} is a reserved device name on Windows")


@dataclass(frozen=True)
class Key:
    """A checked storage key. Build one with `parse_key` or `make_key`."""

    namespace: str
    folder: str
    name: str  # the rest, `/`-separated

    @property
    def area(self) -> Area:
        return FOLDERS[self.folder]

    @property
    def parts(self) -> tuple[str, ...]:
        return (self.namespace, self.folder, *self.name.split("/"))

    def __str__(self) -> str:
        return f"{self.namespace}/{self.folder}/{self.name}"


def parse_key(key: str) -> Key:
    """Check a whole key (`pontiac/web/ab12.webp`) and split it into its parts."""
    if not isinstance(key, str) or len(key) > MAX_KEY_LENGTH:
        raise InvalidKeyError("a storage key is a string of at most 512 characters")
    parts = key.split("/")
    if len(parts) < 3:
        raise InvalidKeyError(f"{key!r} needs a namespace, a folder and a name")
    namespace, folder, *names = parts
    check_namespace(namespace)
    if folder not in FOLDERS:
        raise InvalidKeyError(f"{folder!r} is not a storage folder ({', '.join(FOLDERS)})")
    for name in names:
        _check_name(name)
    return Key(namespace, folder, "/".join(names))


def make_key(namespace: str, path: str) -> Key:
    """The key for `path` (`web/ab12.webp`) inside `namespace`. `path` cannot leave
    the namespace: `../other/web/x` is refused, like any other bad name."""
    return parse_key(f"{check_namespace(namespace)}/{path}")
