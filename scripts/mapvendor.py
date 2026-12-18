"""Fetch the map's browser files and build its style, from pinned, checked sources.

    python scripts/vendor-map-assets.py

Writes, replacing what was there:

- `app/static/vendor/maplibre-gl-{version}/`: MapLibre GL JS (ES modules: the
  library, its worker, its CSS) and its license.
- `app/static/vendor/pmtiles-{version}/`: the pmtiles protocol for MapLibre
  (`pmtiles.js`, which sets the global `pmtiles`) and its license.
- `app/static/vendor/terra-draw-{version}-maplibre-{version}/`: Terra Draw, the
  drawing tools of the map settings page, and its MapLibre adapter (ES modules),
  with `index.js`, which exports both, and their license. The adapter's
  `import ... from "terra-draw"` is pointed at the file beside it, so the browser
  needs no import map (`point_adapter_at_terra_draw`).
- `app/static/map/fonts/`: the glyphs (font PBFs) the style uses, and their license.
- `app/static/map/sprites/`: the light sprite sheets, and their license.
- `app/static/map/style.json`: the Protomaps "light" style in English, with our
  changes (`adjust_style`), and the style's license as `app/static/map/LICENSE.md`.

The output is committed; this script only runs to move to new versions. Change the
version, URL and checksum below together, run it, and look at a map before
committing. Building the style runs the Protomaps style package with Node.js, which
is needed for this script only.

Every download is checked against its pinned SHA-256 (or the npm registry's SHA-512
integrity). Build the whole set in a staging directory before replacing any assets.
"""

import base64
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC = REPO_ROOT / "app" / "static"
VENDOR = STATIC / "vendor"
MAP = STATIC / "map"

MAPLIBRE_VERSION = "6.22.0"
PMTILES_JS_VERSION = "4.5.0"
BASEMAPS_VERSION = "5.7.2"
TERRA_DRAW_VERSION = "1.40.0"
TERRA_DRAW_ADAPTER_VERSION = "1.5.0"  # terra-draw-maplibre-gl-adapter
TERRA_DRAW_FOLDER = f"terra-draw-{TERRA_DRAW_VERSION}-maplibre-{TERRA_DRAW_ADAPTER_VERSION}"
ASSETS_COMMIT = "028c18f713baecad011301ff7a69acc39bcc2ae7"  # protomaps/basemaps-assets

FLAVOR = "light"
LANGUAGE = "en"
FONTS = ("Noto Sans Regular", "Noto Sans Medium", "Noto Sans Italic")
SPRITE_FILES = ("light.json", "light.png", "light@2x.json", "light@2x.png")

SOURCE = "protomaps"
"""The style's one vector source. Its URL is set by the page (`app/static/js/map.js`)."""
SOURCE_PLACEHOLDER = "pmtiles://set-by-the-page"
GLYPHS_URL = "/static/map/fonts/{fontstack}/{range}.pbf"
SPRITE_URL = "/static/map/sprites/light"
ATTRIBUTION = (
    '<a href="https://protomaps.com">Protomaps</a> '
    '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
)

REMOVED_LAYERS = frozenset({"pois", "address_label"})
"""Points of interest and house numbers: they would crowd and compete with the photo
markers drawn on top of the map."""


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str | None = None
    sha512_integrity: str | None = None  # npm's "sha512-<base64>"


MAPLIBRE = Download(
    f"https://registry.npmjs.org/maplibre-gl/-/maplibre-gl-{MAPLIBRE_VERSION}.tgz",
    sha512_integrity="sha512-lJvy2ribYNUFdCkhbQd2O4vxIFXMidCwvmGb9t8YVoghX9OEjjr4aerE55heC0QbjkQ7Ajby2U7zjBj4jcxCNg==",
)
PMTILES_JS = Download(
    f"https://registry.npmjs.org/pmtiles/-/pmtiles-{PMTILES_JS_VERSION}.tgz",
    sha512_integrity="sha512-CBeD4SoUluFziGdy/8k7FOjQxQy486n+929W/tWophauvMICpkZ26vGBWhDt/6b1FZQWNaf4jFdT/5+q0Wii5w==",
)
BASEMAPS = Download(
    f"https://registry.npmjs.org/@protomaps/basemaps/-/basemaps-{BASEMAPS_VERSION}.tgz",
    sha512_integrity="sha512-K1Yk6bWdULulYg+R2QRVXx4NzJZan5YQhpejEG0c1/sXruJrfPIPZuakpf3jwAgVmjIRVQwAv+yRafDeN0aaUQ==",
)
ASSETS = Download(
    f"https://codeload.github.com/protomaps/basemaps-assets/tar.gz/{ASSETS_COMMIT}",
    sha256="57e40e8c512bd8042d0a3a251f19d0d1c8523ad963c666c3c6643bada4dc92d0",
)
TERRA_DRAW = Download(
    f"https://registry.npmjs.org/terra-draw/-/terra-draw-{TERRA_DRAW_VERSION}.tgz",
    sha512_integrity="sha512-HMq/Eo0pU5nAm+KqKYYCoTChenh5PWXOFguIwIM1+w6jy7+smBElC3a7NRRqLGBb9oq/zOVZYypFUMui+JeqIA==",
)
TERRA_DRAW_ADAPTER = Download(
    "https://registry.npmjs.org/terra-draw-maplibre-gl-adapter/-/"
    f"terra-draw-maplibre-gl-adapter-{TERRA_DRAW_ADAPTER_VERSION}.tgz",
    sha512_integrity="sha512-wUv7WDIKln+cWkJOJZ68cOLwFhcBXlSN3GF56Dx8GLnmTTnQEZbIyzWRHjsxhn+TOXvxBOlCDl5JmCghIW3L4g==",
)
# The npm packages of pmtiles, Terra Draw and the basemap style carry no license file.
PMTILES_LICENSE = Download(
    "https://raw.githubusercontent.com/protomaps/PMTiles/"
    "2a924423ca7db9a17157e5b17cb50437ac2c5f62/LICENSE",
    sha256="0371c38f338835f7fc13ed71176f3d92144e22c8b736a31cced57adbbeb647b3",
)
TERRA_DRAW_LICENSE = Download(  # the repository's, at the terra-draw@1.40.0 tag
    "https://raw.githubusercontent.com/JamesLMilner/terra-draw/"
    "a598ae63393eceb5b31f88aeee7000bdf0f55f60/LICENSE",
    sha256="78f5dfcbb9d43a76b4919d79dbd23381bb9cb48b4b40e49c050bbc175e3e7e28",
)
BASEMAPS_LICENSE = Download(
    "https://raw.githubusercontent.com/protomaps/basemaps/"
    "42ffaaa4a85a41bfcb23e43cc0f5b492a5eca123/LICENSE.md",
    sha256="74f975cfedd168098c43b5cfd6e587e40604684c4ffcec3e90d24b3b09c061b0",
)
SPRITES_LICENSE = Download(
    "https://raw.githubusercontent.com/tangrams/icons/"
    "92510779634f4a006c61ea70e50cb8c52c765a81/LICENSE.md",
    sha256="46d0ca73c10d7366ef7bf3932d8508267096393ccc9ef3a41d1b1d1fe37023f1",
)


class VendorError(Exception):
    """The map assets could not be verified or installed."""


def fetch(download: Download) -> bytes:
    # Only the pinned https URLs above.
    request = urllib.request.Request(download.url, headers={"User-Agent": "theold.town-vendor"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
        data: bytes = response.read()
    check(data, download)
    return data


def check(data: bytes, download: Download) -> None:
    if download.sha256 is not None:
        actual = hashlib.sha256(data).hexdigest()
        if actual != download.sha256:
            raise VendorError(f"{download.url}: SHA-256 is {actual}, expected {download.sha256}")
    elif download.sha512_integrity is not None:
        actual = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
        if actual != download.sha512_integrity:
            raise VendorError(f"{download.url}: integrity is {actual}")
    else:
        raise VendorError(f"{download.url}: no checksum pinned")


def tar_files(archive: bytes) -> dict[str, bytes]:
    """Every regular file in a `.tar.gz`, by its path without the top folder."""
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tarred:
        for member in tarred.getmembers():
            if not member.isfile():
                continue
            extracted = tarred.extractfile(member)
            if extracted is not None:
                files[member.name.split("/", 1)[1]] = extracted.read()
    return files


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def vendor_maplibre(vendor: Path) -> None:
    files = tar_files(fetch(MAPLIBRE))
    target = vendor / f"maplibre-gl-{MAPLIBRE_VERSION}"
    for name in ("maplibre-gl.mjs", "maplibre-gl-worker.mjs", "maplibre-gl.css"):
        write(target / name, files[f"dist/{name}"])
    write(target / "LICENSE.txt", files["LICENSE.txt"])


def vendor_pmtiles(vendor: Path) -> None:
    files = tar_files(fetch(PMTILES_JS))
    target = vendor / f"pmtiles-{PMTILES_JS_VERSION}"
    write(target / "pmtiles.js", files["dist/pmtiles.js"])
    write(target / "LICENSE", fetch(PMTILES_LICENSE))


TERRA_DRAW_MODULE = "terra-draw.module.js"
TERRA_DRAW_ADAPTER_MODULE = "terra-draw-maplibre-gl-adapter.module.js"
TERRA_DRAW_INDEX = (
    f'export * from "./{TERRA_DRAW_MODULE}";\n'
    f'export {{ TerraDrawMapLibreGLAdapter }} from "./{TERRA_DRAW_ADAPTER_MODULE}";\n'
)
"""The module the page loads: one URL for both, so the adapter and the page share
one copy of Terra Draw."""


def point_adapter_at_terra_draw(adapter: bytes) -> bytes:
    """The adapter module with its one import of `terra-draw` (a bare name, which
    browsers resolve only with an import map) pointed at the file beside it."""
    bare = b'from"terra-draw"'
    if adapter.count(bare) != 1:
        raise VendorError(f"expected one {bare.decode()!r} in the Terra Draw adapter")
    return adapter.replace(bare, f'from"./{TERRA_DRAW_MODULE}"'.encode())


def vendor_terra_draw(vendor: Path) -> None:
    library = tar_files(fetch(TERRA_DRAW))
    adapter = tar_files(fetch(TERRA_DRAW_ADAPTER))
    target = vendor / TERRA_DRAW_FOLDER
    write(target / TERRA_DRAW_MODULE, library[f"dist/{TERRA_DRAW_MODULE}"])
    write(
        target / TERRA_DRAW_ADAPTER_MODULE,
        point_adapter_at_terra_draw(adapter[f"dist/{TERRA_DRAW_ADAPTER_MODULE}"]),
    )
    write(target / "index.js", TERRA_DRAW_INDEX.encode())
    write(target / "LICENSE", fetch(TERRA_DRAW_LICENSE))


def vendor_fonts_and_sprites(assets: Path) -> None:
    files = tar_files(fetch(ASSETS))
    fonts = assets / "fonts"
    for font in FONTS:
        found = {path: data for path, data in files.items() if path.startswith(f"fonts/{font}/")}
        if not found:
            raise VendorError(f"no glyphs for {font!r} in basemaps-assets")
        for path, data in found.items():
            write(fonts / path.removeprefix("fonts/"), data)
    write(fonts / "OFL.txt", files["fonts/OFL.txt"])
    sprites = assets / "sprites"
    for name in SPRITE_FILES:
        write(sprites / name, files[f"sprites/v4/{name}"])
    write(sprites / "LICENSE.md", fetch(SPRITES_LICENSE))


def protomaps_layers() -> list[dict[str, Any]]:
    """The Protomaps style's layers for `FLAVOR` and `LANGUAGE`, made by its own
    package (run with Node.js)."""
    files = tar_files(fetch(BASEMAPS))
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / "basemaps.cjs"
        package.write_bytes(files["dist/cjs/index.cjs"])
        script = (
            f"const b = require({json.dumps(str(package))});"
            f"const layers = b.layers({json.dumps(SOURCE)}, b.namedFlavor({json.dumps(FLAVOR)}),"
            f" {{lang: {json.dumps(LANGUAGE)}}});"
            "process.stdout.write(JSON.stringify(layers));"
        )
        result = subprocess.run(  # noqa: S603 (a fixed script; the package path is ours)
            ["node", "-e", script],  # noqa: S607 (Node.js on PATH)
            capture_output=True,
            text=True,
            check=True,
            encoding="utf-8",
        )
    layers: list[dict[str, Any]] = json.loads(result.stdout)
    return layers


def adjust_style(layers: list[dict[str, Any]]) -> dict[str, Any]:
    """The style document: our glyphs, sprites and source, without `REMOVED_LAYERS`."""
    return {
        "version": 8,
        "name": f"The Old Town ({FLAVOR}, from Protomaps basemaps {BASEMAPS_VERSION})",
        "glyphs": GLYPHS_URL,
        "sprite": SPRITE_URL,
        "sources": {
            SOURCE: {"type": "vector", "url": SOURCE_PLACEHOLDER, "attribution": ATTRIBUTION}
        },
        "layers": [layer for layer in layers if layer["id"] not in REMOVED_LAYERS],
    }


def build_style(assets: Path) -> None:
    style = adjust_style(protomaps_layers())
    (assets / "style.json").write_text(
        json.dumps(style, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    write(assets / "LICENSE.md", fetch(BASEMAPS_LICENSE))


def finish_rollback(backup: Path) -> None:
    if any(backup.iterdir()):
        raise VendorError(
            f"Could not restore all map assets. Recover the remaining files from {backup}"
        )
    backup.rmdir()


def install(vendor: Path, assets: Path) -> None:
    """Swap only the managed paths. Undo completed renames if a later one fails."""
    VENDOR.mkdir(parents=True, exist_ok=True)
    MAP.mkdir(parents=True, exist_ok=True)
    old_versions = [
        old
        for pattern in ("maplibre-gl-*", "pmtiles-*", "terra-draw-*")
        for old in VENDOR.glob(pattern)
        if old.is_dir() and not (vendor / old.name).exists()
    ]
    # Keep backups outside staging so a failed rollback leaves them recoverable.
    backup = Path(tempfile.mkdtemp(dir=STATIC.parent, prefix="map-backup-"))
    with ExitStack() as rollback:
        rollback.callback(finish_rollback, backup)
        for staged, destination in ((vendor, VENDOR), (assets, MAP)):
            for new in list(staged.iterdir()):
                target = destination / new.name
                if target.exists():
                    saved = target.rename(backup / target.name)
                    rollback.callback(saved.rename, target)
                new.rename(target)
                rollback.callback(target.rename, new)
        # Retire earlier versions only once all replacements are in place.
        for old in old_versions:
            saved = old.rename(backup / old.name)
            rollback.callback(saved.rename, old)
        rollback.pop_all()
    shutil.rmtree(backup)


def main() -> int:
    with tempfile.TemporaryDirectory(dir=STATIC.parent, prefix="map-stage-") as folder:
        vendor = Path(folder) / "vendor"
        assets = Path(folder) / "map"
        vendor_maplibre(vendor)
        vendor_pmtiles(vendor)
        vendor_terra_draw(vendor)
        vendor_fonts_and_sprites(assets)
        build_style(assets)
        install(vendor, assets)
    print(f"Wrote {VENDOR.relative_to(REPO_ROOT)} and {MAP.relative_to(REPO_ROOT)}.")
    return 0
