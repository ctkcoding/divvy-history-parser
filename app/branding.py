"""Shared app identity and legacy-name compatibility helpers."""

from __future__ import annotations

import os

APP_NAME = "Bikeshare History"
APP_SLUG = "bikeshare-history"
APP_MARKER = APP_SLUG
DATA_DIR_NAME = "BikeshareHistory"

ENV_PREFIX = "BIKESHARE_"
LEGACY_ENV_PREFIX = "DIVVY_"
LEGACY_DATA_DIR_NAME = "DivvyHistory"
LEGACY_APP_MARKERS = ("divvy-history",)


def env_value(suffix: str, default: str | None = None) -> str | None:
    """Read a BIKESHARE_* variable, falling back to the legacy DIVVY_* name."""
    primary = os.environ.get(f"{ENV_PREFIX}{suffix}")
    if primary is not None:
        return primary
    legacy = os.environ.get(f"{LEGACY_ENV_PREFIX}{suffix}")
    if legacy is not None:
        return legacy
    return default


def env_flag(suffix: str, default: str = "0") -> bool:
    """Read a boolean BIKESHARE_* flag (falling back to DIVVY_*)."""
    return (env_value(suffix, default) or default) == "1"


def is_app_marker(value: object) -> bool:
    """True for the current app marker or a supported legacy marker."""
    return value in (APP_MARKER, *LEGACY_APP_MARKERS)
