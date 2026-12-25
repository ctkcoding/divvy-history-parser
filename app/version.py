"""App version for banner + /version endpoint.

The canonical release version lives in the repo-root ``VERSION`` file, which
CI bumps and tags on every merge to main. Build scripts rewrite
``__version__`` before freezing the simple app; unstamped local development
runs report the ``VERSION`` file when present, else ``0.0.0-dev``.
"""

from __future__ import annotations

from pathlib import Path

__version__ = "0.0.0-dev"

_STAMP_UNSET = "0.0.0-dev"


def get_version() -> str:
    """Return the stamped build version, or the repo ``VERSION`` when unstamped."""
    if __version__ != _STAMP_UNSET:
        return __version__
    version_file = Path(__file__).resolve().parent.parent / "VERSION"
    try:
        text = version_file.read_text(encoding="utf-8").strip()
    except OSError:
        return __version__
    return text or __version__
