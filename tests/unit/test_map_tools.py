"""The development tools for the map: installing `pmtiles`
(scripts/pmtilesinstall.py) and vendoring the map's browser files
(scripts/mapvendor.py). Nothing here downloads anything."""

import base64
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

import mapvendor
import pmtilesinstall
from app.templating import STATIC_DIR
from pmtilesinstall import InstallError, asset_for, binary_name, check_sha256, extract_binary


@pytest.mark.parametrize(
    ("system", "machine", "filename"),
    [
        ("Windows", "AMD64", "go-pmtiles_1.31.2_Windows_x86_64.zip"),
        ("Linux", "x86_64", "go-pmtiles_1.31.2_Linux_x86_64.tar.gz"),
        ("Linux", "aarch64", "go-pmtiles_1.31.2_Linux_arm64.tar.gz"),
        ("Darwin", "arm64", "go-pmtiles-1.31.2_Darwin_arm64.zip"),
    ],
)
def test_each_platform_gets_its_release(system: str, machine: str, filename: str) -> None:
    asset = asset_for(system, machine)
    assert asset.filename == filename
    assert len(asset.sha256) == 64


def test_an_unknown_platform_is_refused() -> None:
    with pytest.raises(InstallError, match="no pmtiles"):
        asset_for("Plan9", "mips")


def test_every_pinned_release_is_this_version() -> None:
    for asset in pmtilesinstall.ASSETS.values():
        assert pmtilesinstall.VERSION in asset.filename


def test_a_wrong_checksum_is_refused() -> None:
    data = b"release"
    check_sha256(data, hashlib.sha256(data).hexdigest())
    with pytest.raises(InstallError, match="checksum mismatch"):
        check_sha256(data, "0" * 64)


def test_the_program_is_found_in_a_zip() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipped:
        zipped.writestr("README.md", "read me")
        zipped.writestr("pmtiles.exe", b"program")
    assert extract_binary(buffer.getvalue(), "x.zip", "pmtiles.exe") == b"program"


def test_the_program_is_found_in_a_tarball() -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tarred:
        info = tarfile.TarInfo("pmtiles")
        info.size = len(b"program")
        tarred.addfile(info, io.BytesIO(b"program"))
    assert extract_binary(buffer.getvalue(), "x.tar.gz", "pmtiles") == b"program"


def test_a_release_without_the_program_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipped:
        zipped.writestr("README.md", "read me")
    with pytest.raises(InstallError, match="is not in"):
        extract_binary(buffer.getvalue(), "x.zip", "pmtiles.exe")


def test_the_program_name_follows_the_system() -> None:
    assert (binary_name("Windows"), binary_name("Linux")) == ("pmtiles.exe", "pmtiles")


def test_a_program_that_does_not_run_has_no_version(tmp_path: Path) -> None:
    assert pmtilesinstall.installed_version(tmp_path / "missing") is None


def test_downloads_are_checked() -> None:
    data = b"package"
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    mapvendor.check(data, mapvendor.Download("u", sha512_integrity=integrity))
    mapvendor.check(data, mapvendor.Download("u", sha256=hashlib.sha256(data).hexdigest()))
    for bad in (
        mapvendor.Download("u", sha512_integrity="sha512-AAAA"),
        mapvendor.Download("u", sha256="0" * 64),
        mapvendor.Download("u"),
    ):
        with pytest.raises(mapvendor.VendorError):
            mapvendor.check(data, bad)


def stub_basemaps(monkeypatch: pytest.MonkeyPatch, module: str) -> None:
    if shutil.which("node") is None:
        pytest.skip("Generating the map style requires Node.js")
    data = module.encode("utf-8")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo("package/dist/cjs/index.cjs")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    monkeypatch.setattr(mapvendor, "fetch", lambda download: buffer.getvalue())


def test_protomaps_layers_reads_utf8_json_from_node(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_basemaps(
        monkeypatch,
        "exports.namedFlavor = name => name; exports.layers = source => [{id: 'rivière', source}];",
    )
    assert mapvendor.protomaps_layers() == [{"id": "rivière", "source": mapvendor.SOURCE}]


def test_protomaps_layers_reports_node_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_basemaps(monkeypatch, "console.error('style failed'); process.exit(7);")
    with pytest.raises(subprocess.CalledProcessError) as error:
        mapvendor.protomaps_layers()
    assert error.value.returncode == 7
    assert "style failed" in error.value.stderr


def test_the_style_is_adjusted() -> None:
    layers = [{"id": "earth"}, {"id": "pois"}, {"id": "address_label"}, {"id": "water"}]
    style = mapvendor.adjust_style(layers)
    assert [layer["id"] for layer in style["layers"]] == ["earth", "water"]
    assert style["glyphs"] == "/static/map/fonts/{fontstack}/{range}.pbf"
    assert style["sources"]["protomaps"]["url"] == mapvendor.SOURCE_PLACEHOLDER


def test_the_committed_style_matches_the_vendoring_script() -> None:
    committed = json.loads((Path(STATIC_DIR) / "map" / "style.json").read_text(encoding="utf-8"))
    assert committed["sources"] == mapvendor.adjust_style([])["sources"]
    assert (committed["glyphs"], committed["sprite"]) == (
        mapvendor.GLYPHS_URL,
        mapvendor.SPRITE_URL,
    )
    assert (Path(STATIC_DIR) / "vendor" / f"maplibre-gl-{mapvendor.MAPLIBRE_VERSION}").is_dir()
    assert (Path(STATIC_DIR) / "vendor" / f"pmtiles-{mapvendor.PMTILES_JS_VERSION}").is_dir()
    component = (Path(STATIC_DIR).parent / "templates" / "components" / "map.html").read_text(
        encoding="utf-8"
    )
    assert f"vendor/maplibre-gl-{mapvendor.MAPLIBRE_VERSION}" in component
    assert f"vendor/pmtiles-{mapvendor.PMTILES_JS_VERSION}" in component
    # The page's copy of the placeholder must match the script's.
    script = (Path(STATIC_DIR) / "js" / "map.js").read_text(encoding="utf-8")
    assert f'"{mapvendor.SOURCE_PLACEHOLDER}"' in script


def test_the_terra_draw_adapter_imports_the_file_beside_it() -> None:
    adapter = b'import{TerraDrawExtend as e}from"terra-draw";var n=1;'
    pointed = mapvendor.point_adapter_at_terra_draw(adapter)
    assert pointed == b'import{TerraDrawExtend as e}from"./terra-draw.module.js";var n=1;'
    for bad in (b"var n=1;", adapter + adapter):
        with pytest.raises(mapvendor.VendorError):
            mapvendor.point_adapter_at_terra_draw(bad)


def test_the_committed_terra_draw_matches_the_vendoring_script() -> None:
    folder = Path(STATIC_DIR) / "vendor" / mapvendor.TERRA_DRAW_FOLDER
    assert (folder / "index.js").read_text(encoding="utf-8") == mapvendor.TERRA_DRAW_INDEX
    adapter = (folder / mapvendor.TERRA_DRAW_ADAPTER_MODULE).read_text(encoding="utf-8")
    assert 'from"terra-draw"' not in adapter
    assert f'from"./{mapvendor.TERRA_DRAW_MODULE}"' in adapter
    assert (folder / "LICENSE").is_file()
    component = (Path(STATIC_DIR).parent / "templates" / "components" / "map.html").read_text(
        encoding="utf-8"
    )
    assert f'"vendor/{mapvendor.TERRA_DRAW_FOLDER}"' in component
