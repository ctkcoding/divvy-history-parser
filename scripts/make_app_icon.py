"""Generate the placeholder app icon (assets/divvy-icon.icns).

PyInstaller's built-in default icons are missing from some installations, and
the simple app bundle needs an explicit icon. This script writes simple
solid-color PNGs (stdlib only) into an iconset under build/tmp/ and converts
them with the macOS ``iconutil`` tool. The design is a teal disc with a white
ring — a stand-in; replace with real branding when available.

Usage: parser/venv/bin/python scripts/make_app_icon.py
"""

from __future__ import annotations

import struct
import subprocess
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ICONSET = REPO_ROOT / "build" / "tmp" / "divvy-icon.iconset"
OUTPUT = REPO_ROOT / "assets" / "divvy-icon.icns"

# Standard iconset slot sizes (pixels).
SIZES = {
    "icon_16x16.png": 16,
    "icon_16x16@2x.png": 32,
    "icon_32x32.png": 32,
    "icon_32x32@2x.png": 64,
    "icon_128x128.png": 128,
    "icon_128x128@2x.png": 256,
    "icon_256x256.png": 256,
    "icon_256x256@2x.png": 512,
    "icon_512x512.png": 512,
    "icon_512x512@2x.png": 1024,
}

BACKGROUND = (46, 125, 107)  # teal
RING = (255, 255, 255)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def write_png(path: Path, size: int) -> None:
    """Write an RGB PNG: teal disc, white ring, transparent corners."""
    rows = bytearray()
    center = (size - 1) / 2
    radius = size / 2 - size * 0.04
    ring_outer = radius * 0.72
    ring_inner = radius * 0.46
    for y in range(size):
        rows.append(0)  # filter type 0 per scanline
        for x in range(size):
            distance = ((x - center) ** 2 + (y - center) ** 2) ** 0.5
            if distance > radius:
                rows += bytes((0, 0, 0, 0))  # RGBA transparent corner
            elif ring_inner <= distance <= ring_outer:
                rows += bytes(RING) + b"\xff"
            else:
                rows += bytes(BACKGROUND) + b"\xff"
    # RGBA PNG (color type 6) so corners are transparent.
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def main() -> None:
    ICONSET.mkdir(parents=True, exist_ok=True)
    for name, size in SIZES.items():
        write_png(ICONSET / name, size)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["iconutil", "-c", "icns", str(ICONSET), "-o", str(OUTPUT)],
        check=True,
    )
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
