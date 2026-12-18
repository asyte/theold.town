"""Exercise the whole map asset refresh in a disposable tree, without downloads."""

import json
import subprocess
from pathlib import Path

import pytest

import mapvendor


@pytest.fixture
def static(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "static"
    monkeypatch.setattr(mapvendor, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mapvendor, "STATIC", root)
    monkeypatch.setattr(mapvendor, "VENDOR", root / "vendor")
    monkeypatch.setattr(mapvendor, "MAP", root / "map")
    for name in (
        "vendor/maplibre-gl-old/maplibre-gl.mjs",
        "vendor/pmtiles-old/pmtiles.js",
        "vendor/terra-draw-old/index.js",
        f"vendor/{mapvendor.TERRA_DRAW_FOLDER}/obsolete.js",
        "vendor/unrelated/library.js",
        "map/fonts/old.pbf",
        "map/sprites/light.png",
        "map/style.json",
        "map/LICENSE.md",
        "map/notes.txt",
    ):
        mapvendor.write(root / name, b"old")

    files = {
        "dist/maplibre-gl.mjs": b"library",
        "dist/maplibre-gl-worker.mjs": b"worker",
        "dist/maplibre-gl.css": b"css",
        "LICENSE.txt": b"license",
        "dist/pmtiles.js": b"pmtiles",
        f"dist/{mapvendor.TERRA_DRAW_MODULE}": b"draw",
        f"dist/{mapvendor.TERRA_DRAW_ADAPTER_MODULE}": b'import{x}from"terra-draw"',
        "fonts/OFL.txt": b"license",
        **{f"fonts/{font}/0-255.pbf": b"glyphs" for font in mapvendor.FONTS},
        **{f"sprites/v4/{name}": b"sprite" for name in mapvendor.SPRITE_FILES},
    }
    monkeypatch.setattr(mapvendor, "fetch", lambda download: b"new")
    monkeypatch.setattr(mapvendor, "tar_files", lambda data: files)
    monkeypatch.setattr(mapvendor, "protomaps_layers", lambda: [{"id": "earth"}])
    return root


def contents(root: Path) -> dict[Path, bytes]:
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    "failed", ["MAPLIBRE", "PMTILES_JS", "TERRA_DRAW", "SPRITES_LICENSE", "BASEMAPS_LICENSE"]
)
def test_failed_download_preserves_all_assets(
    static: Path, monkeypatch: pytest.MonkeyPatch, failed: str
) -> None:
    def fetch(download: mapvendor.Download) -> bytes:
        if download == getattr(mapvendor, failed):
            raise ConnectionResetError("interrupted")
        return b"new"

    monkeypatch.setattr(mapvendor, "fetch", fetch)
    before = contents(static.parent)
    with pytest.raises(ConnectionResetError, match="interrupted"):
        mapvendor.main()
    assert contents(static.parent) == before


def test_failed_style_preserves_all_assets(static: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise subprocess.CalledProcessError(7, "node")

    monkeypatch.setattr(mapvendor, "protomaps_layers", fail)
    before = contents(static.parent)
    with pytest.raises(subprocess.CalledProcessError):
        mapvendor.main()
    assert contents(static.parent) == before


def test_bad_adapter_checksum_preserves_all_assets(
    static: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fetch(download: mapvendor.Download) -> bytes:
        if download == mapvendor.TERRA_DRAW_ADAPTER:
            mapvendor.check(b"corrupt", download)
        return b"new"

    monkeypatch.setattr(mapvendor, "fetch", fetch)
    before = contents(static.parent)
    with pytest.raises(mapvendor.VendorError, match="integrity"):
        mapvendor.main()
    assert contents(static.parent) == before


def test_failed_install_restores_all_assets(static: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rename = Path.rename

    def fail_install(path: Path, target: Path) -> Path:
        if path.parent.name == "map" and target == static / "map/style.json":
            raise PermissionError("locked")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_install)
    before = contents(static.parent)
    with pytest.raises(PermissionError, match="locked"):
        mapvendor.main()
    assert contents(static.parent) == before
    assert list(static.parent.iterdir()) == [static]


def test_failed_restore_keeps_the_backup(static: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rename = Path.rename

    def lock_style(path: Path, target: Path) -> Path:
        if target == static / "map/style.json":
            raise PermissionError("locked")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", lock_style)
    with pytest.raises(mapvendor.VendorError) as error:
        mapvendor.main()
    (backup,) = static.parent.glob("map-backup-*")
    assert str(backup) in str(error.value)
    assert (backup / "style.json").read_bytes() == b"old"


def test_refresh_replaces_only_managed_assets(static: Path) -> None:
    assert mapvendor.main() == 0
    vendor = static / "vendor"
    assert {p.name for p in vendor.iterdir()} == {
        f"maplibre-gl-{mapvendor.MAPLIBRE_VERSION}",
        f"pmtiles-{mapvendor.PMTILES_JS_VERSION}",
        mapvendor.TERRA_DRAW_FOLDER,
        "unrelated",
    }
    assert (vendor / "unrelated/library.js").read_bytes() == b"old"
    assert not (vendor / mapvendor.TERRA_DRAW_FOLDER / "obsolete.js").exists()
    assets = static / "map"
    assert (assets / "notes.txt").read_bytes() == b"old"
    assert not (assets / "fonts/old.pbf").exists()
    assert (assets / "sprites/light.png").read_bytes() == b"sprite"
    assert (assets / "LICENSE.md").read_bytes() == b"new"
    assert json.loads((assets / "style.json").read_bytes())["layers"] == [{"id": "earth"}]
    assert list(static.parent.iterdir()) == [static]
