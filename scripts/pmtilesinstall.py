"""Download the pinned `pmtiles` command-line tool for this computer and check it.

`pmtiles` (https://github.com/protomaps/go-pmtiles) cuts map areas out of the online
Protomaps build (`app/tiles/basemap.py`). It is one program with no dependencies.
`scripts/install-pmtiles.py` puts it next to Python in the virtual environment
(`.venv/Scripts` on Windows, `.venv/bin` elsewhere), which is on `PATH` whenever
the environment is active; the app finds it there, or wherever `PMTILES_BIN` says.

Each release file's SHA-256 is pinned below. A download that does not match is
refused and nothing is installed. To move to a new release, change `VERSION` and
the checksums, from the release page or from
`https://api.github.com/repos/protomaps/go-pmtiles/releases/tags/v{VERSION}`
(each asset's `digest`), and check one download by hand.
"""

import hashlib
import io
import platform
import shutil
import stat
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

VERSION = "1.31.2"
RELEASES = f"https://github.com/protomaps/go-pmtiles/releases/download/v{VERSION}"


@dataclass(frozen=True)
class Asset:
    filename: str
    sha256: str


# (platform.system(), normalized machine): the release file and its SHA-256.
ASSETS: dict[tuple[str, str], Asset] = {
    ("Windows", "x86_64"): Asset(
        f"go-pmtiles_{VERSION}_Windows_x86_64.zip",
        "a658baa4d7e55020aef6ca17bd9ff9faa1582671266b36f58c52db0ac8e785a1",
    ),
    ("Windows", "arm64"): Asset(
        f"go-pmtiles_{VERSION}_Windows_arm64.zip",
        "8780a17453c63af757917a694cbbb50b943db89cc3f1b07e6fd62c1ff8e6963b",
    ),
    ("Linux", "x86_64"): Asset(
        f"go-pmtiles_{VERSION}_Linux_x86_64.tar.gz",
        "3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f",
    ),
    ("Linux", "arm64"): Asset(
        f"go-pmtiles_{VERSION}_Linux_arm64.tar.gz",
        "f8bd47e7ea866863489cad588fbaf2f31f42e5821f7a03f009b3769f05801cb1",
    ),
    ("Darwin", "x86_64"): Asset(
        f"go-pmtiles-{VERSION}_Darwin_x86_64.zip",
        "1f0dc02eee6c58312dd6c509faee1b5c32f0596568af1bf51f1b034e7a88a65b",
    ),
    ("Darwin", "arm64"): Asset(
        f"go-pmtiles-{VERSION}_Darwin_arm64.zip",
        "40528f7f616fcbf91207cd48c8fc023d213f6d86c0cbf1f748732803d1880f3d",
    ),
}

_MACHINES = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}


class InstallError(Exception):
    """The tool could not be installed. The message says why."""


def asset_for(system: str, machine: str) -> Asset:
    """The release file for a system and machine, as `platform` names them."""
    found = ASSETS.get((system, _MACHINES.get(machine.lower(), machine.lower())))
    if found is None:
        raise InstallError(f"no pmtiles {VERSION} release for {system} {machine}")
    return found


def binary_name(system: str) -> str:
    return "pmtiles.exe" if system == "Windows" else "pmtiles"


def default_destination() -> Path:
    """The folder of this Python's scripts: the virtual environment's when it is active."""
    return Path(sysconfig.get_path("scripts"))


def check_sha256(data: bytes, expected: str) -> None:
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise InstallError(f"checksum mismatch: expected {expected}, got {actual}")


def extract_binary(archive: bytes, filename: str, name: str) -> bytes:
    """The program `name` from a release archive (`.zip` or `.tar.gz`)."""
    if filename.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            for info in zipped.infolist():
                if Path(info.filename).name == name:
                    return zipped.read(info)
    else:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tarred:
            for member in tarred.getmembers():
                if member.isfile() and Path(member.name).name == name:
                    extracted = tarred.extractfile(member)
                    if extracted is not None:
                        return extracted.read()
    raise InstallError(f"{name} is not in {filename}")


def installed_version(program: Path) -> str | None:
    """The version `program` reports, or None if it does not run."""
    try:
        result = subprocess.run(  # noqa: S603 (the program this script installed)
            [str(program), "version"], capture_output=True, text=True, timeout=30, check=False
        )
    except OSError:
        return None
    # "pmtiles 1.31.2, commit ..., built at ..."
    words = result.stdout.replace(",", " ").split()
    return words[1] if len(words) > 1 and words[0] == "pmtiles" else None


def download(url: str) -> bytes:
    # Only the pinned https release URL.
    request = urllib.request.Request(url, headers={"User-Agent": "theold.town-installer"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
        data: bytes = response.read()
        return data


def install(destination: Path, *, force: bool = False) -> Path:
    """Install the pinned release into `destination`; return the program's path.
    Does nothing if that version is already there, unless `force`."""
    system = platform.system()
    asset = asset_for(system, platform.machine())
    program = destination / binary_name(system)
    if not force and program.exists() and installed_version(program) == VERSION:
        print(f"pmtiles {VERSION} is already installed: {program}")
        return program

    print(f"Downloading {asset.filename}...")
    archive = download(f"{RELEASES}/{asset.filename}")
    check_sha256(archive, asset.sha256)
    binary = extract_binary(archive, asset.filename, binary_name(system))

    destination.mkdir(parents=True, exist_ok=True)
    # Write beside the target, then move into place, so a failed write leaves no
    # half-written program.
    with tempfile.NamedTemporaryFile(dir=destination, delete=False) as temporary:
        temporary.write(binary)
    temporary_path = Path(temporary.name)
    temporary_path.chmod(temporary_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    shutil.move(temporary_path, program)

    reported = installed_version(program)
    if reported != VERSION:
        raise InstallError(f"{program} reports version {reported!r}, expected {VERSION}")
    print(f"Installed pmtiles {VERSION}: {program}")
    return program


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=f"Install the pmtiles {VERSION} tool.")
    parser.add_argument(
        "--dest",
        type=Path,
        default=default_destination(),
        help="folder to put it in (default: this Python's scripts folder, %(default)s)",
    )
    parser.add_argument("--force", action="store_true", help="install even if already there")
    args = parser.parse_args(argv)
    try:
        install(args.dest, force=args.force)
    except (InstallError, OSError) as exc:
        print(f"Could not install pmtiles: {exc}", file=sys.stderr)
        return 1
    return 0
