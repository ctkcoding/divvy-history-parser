"""App version for banner + /version endpoint.

Build scripts rewrite ``__version__`` before freezing the simple app; local
development runs report ``0.0.0-dev``.
"""

from __future__ import annotations

__version__ = "0.0.0-dev"


def get_version() -> str:
    """Return the version string stamped into this build."""
    return __version__
