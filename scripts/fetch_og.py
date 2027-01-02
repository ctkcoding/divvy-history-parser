"""Fetch the pinned open-geocode ``og`` binary for the current platform.

Downloads the pinned v1.1.1 release asset, verifies its SHA-256 against the
pinned manifest, and extracts the ``og`` executable into ``build/tmp/og-bin``
for PyInstaller bundling (``scripts/simple.spec``). Set ``OG_BIN`` to use an
already-downloaded binary instead.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

OG_VERSION = "1.1.1"
RELEASE_BASE = (
    f"https://github.com/open-geocode-rs/open-geocode/releases/download/v{OG_VERSION}"
)
ASSETS = {
    "aarch64-apple-darwin": (
        "open-geocode-aarch64-apple-darwin.tar.xz",
        "6c4e2fdec1f0d28a3199c131b5a6ea363c8cb264f577f26cb3bba355ee99dc06",
    ),
    "x86_64-apple-darwin": (
        "open-geocode-x86_64-apple-darwin.tar.xz",
        "07174ed38bf1d2a69505803eca373e1ae073340fd5891ce2228d316912344540",
    ),
    "x86_64-pc-windows-msvc": (
        "open-geocode-x86_64-pc-windows-msvc.zip",
        "f8bcf1a8a545e206bf6ab5045b1bf15d176dc6edabc0fdad015c3b532d3b2140",
    ),
    "aarch64-unknown-linux-musl": (
        "open-geocode-aarch64-unknown-linux-musl.tar.xz",
        "ba1ab2920f99a8444f1eedd18d2ab998d10222313fcca2a839cecc7487273101",
    ),
    "x86_64-unknown-linux-musl": (
        "open-geocode-x86_64-unknown-linux-musl.tar.xz",
        "5e16027bba5e792b56a5337843f7769475ec942220c9b95be50cf369797e14b8",
    ),
}

REPO_ROOT = Path(__file__).resolve().parent.parent


def _target() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "darwin":
        return "aarch64-apple-darwin" if machine in {"arm64", "aarch64"} else "x86_64-apple-darwin"
    if system == "windows":
        return "x86_64-pc-windows-msvc"
    if machine in {"aarch64", "arm64"}:
        return "aarch64-unknown-linux-musl"
    return "x86_64-unknown-linux-musl"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_binary(archive: Path, target: str, destination: Path) -> None:
    suffix = ".exe" if target.endswith("windows-msvc") else ""
    wanted = {"og" + suffix, "open-geocode" + suffix}
    license_names = ("LICENSE", "NOTICE")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.namelist():
                name = Path(member).name
                if name in wanted:
                    with bundle.open(member) as source, open(
                        destination.parent / name, "wb"
                    ) as out:
                        shutil.copyfileobj(source, out)
                elif name in license_names:
                    out_path = destination.parent / f"OG-{name}"
                    with bundle.open(member) as source, open(out_path, "wb") as out:
                        shutil.copyfileobj(source, out)
    else:
        with tarfile.open(archive, "r:xz") as bundle:
            for member in bundle.getmembers():
                if not member.isfile():
                    continue
                name = Path(member.name).name
                if name in wanted:
                    with bundle.extractfile(member) as source, open(
                        destination.parent / name, "wb"
                    ) as out:
                        shutil.copyfileobj(source, out)
                elif name in license_names:
                    out_path = destination.parent / f"OG-{name}"
                    with bundle.extractfile(member) as source, open(out_path, "wb") as out:
                        shutil.copyfileobj(source, out)
    for name in wanted:
        binary = destination.parent / name
        if binary.is_file():
            binary.chmod(
                binary.stat().st_mode
                | stat.S_IRUSR
                | stat.S_IWUSR
                | stat.S_IXUSR
                | stat.S_IRGRP
                | stat.S_IXGRP
                | stat.S_IROTH
                | stat.S_IXOTH
            )


def _version_ok(binary: Path) -> bool:
    try:
        result = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return OG_VERSION in (result.stdout or "")


def main() -> int:
    destination_dir = Path(
        os.environ.get("OG_BIN_DIR") or REPO_ROOT / "build" / "tmp" / "og-bin"
    )
    executable = "og.exe" if os.name == "nt" else "og"
    destination = destination_dir / executable
    override = os.environ.get("OG_BIN") or os.environ.get("OPEN_GEOCODE_BIN")
    if override:
        source = Path(override).expanduser()
        if not source.is_file():
            print(f"OG_BIN does not exist: {source}", file=sys.stderr)
            return 1
        destination_dir.mkdir(parents=True, exist_ok=True)
        if source.resolve() != destination.resolve():
            shutil.copy2(source, destination)
        destination.chmod(
            destination.stat().st_mode
            | stat.S_IRUSR
            | stat.S_IWUSR
            | stat.S_IXUSR
            | stat.S_IRGRP
            | stat.S_IXGRP
            | stat.S_IROTH
            | stat.S_IXOTH
        )
        build_sibling = source.parent / (
            "open-geocode.exe" if os.name == "nt" else "open-geocode"
        )
        sibling_destination = destination_dir / build_sibling.name
        if build_sibling.is_file() and build_sibling.resolve() != sibling_destination.resolve():
            shutil.copy2(build_sibling, sibling_destination)
            sibling_destination.chmod(
                sibling_destination.stat().st_mode
                | stat.S_IRUSR
                | stat.S_IWUSR
                | stat.S_IXUSR
                | stat.S_IRGRP
                | stat.S_IXGRP
                | stat.S_IROTH
                | stat.S_IXOTH
            )
        print(f"[og] using {destination}")
        return 0
    if destination.is_file() and _version_ok(destination):
        print(f"[og] {destination} already present (v{OG_VERSION})")
        return 0

    target = _target()
    asset_name, expected_sha = ASSETS[target]
    url = f"{RELEASE_BASE}/{asset_name}"
    destination_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination_dir) as scratch:
        archive = Path(scratch) / asset_name
        print(f"[og] downloading {url}")
        request = urllib.request.Request(
            url, headers={"User-Agent": "bikeshare-history-build/1.0"}
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response, open(
                archive, "wb"
            ) as handle:
                shutil.copyfileobj(response, handle)
        except Exception as exc:  # noqa: BLE001 - report the build failure clearly
            print(f"[og] download failed: {exc}", file=sys.stderr)
            return 1
        actual = _sha256(archive)
        if actual != expected_sha:
            print(
                f"[og] sha256 mismatch for {asset_name}: got {actual}, expected {expected_sha}",
                file=sys.stderr,
            )
            return 1
        _extract_binary(archive, target, destination)
    if not _version_ok(destination):
        print(f"[og] extracted binary failed version check: {destination}", file=sys.stderr)
        return 1
    print(f"[og] {destination} (v{OG_VERSION}, {target})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
