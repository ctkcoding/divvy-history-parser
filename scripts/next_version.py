#!/usr/bin/env python3
"""Release version resolution for the simple-app CI pipeline.

The canonical semver lives in the repo-root ``VERSION`` file (plain
``x.y.z``). Patch bumps are automatic: pushing a merge to ``main`` releases
the latest ``v*`` tag's patch + 1. Manual ``x.y`` bumps are made by editing
``VERSION`` in a PR; the pipeline ships that value unchanged when it exceeds
the latest tag. Major/minor are never bumped by the pipeline.

``.github/workflows/build-simple.yml`` feeds this module git facts
(committed version, latest tag, tag pointing at HEAD, whether the latest tag
already descends from HEAD) and acts on the single JSON decision it prints.
The rules are covered by ``tests/test_versioning.py``.
"""

from __future__ import annotations

import argparse
import json
import sys


class InvalidVersion(ValueError):
    """Raised when a version string is not plain ``x.y.z`` semver."""


def parse_version(text: str) -> tuple[int, int, int]:
    """Parse ``x.y.z`` (optional ``v`` prefix) into an integer tuple."""
    cleaned = (text or "").strip().removeprefix("v")
    parts = cleaned.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise InvalidVersion(f"invalid semver: {text!r}")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def format_version(version: tuple[int, int, int]) -> str:
    """Render an integer tuple back as plain ``x.y.z`` semver."""
    return ".".join(str(part) for part in version)


def bump_patch(version: tuple[int, int, int]) -> tuple[int, int, int]:
    """Increment the patch component; major/minor never change here."""
    major, minor, patch = version
    return (major, minor, patch + 1)


def resolve_release(
    code_version: str,
    latest_tag: str = "",
    head_tag: str = "",
    covered: bool = False,
) -> dict:
    """Decide the release for a push to main from git facts.

    Returns a dict with ``action`` (``publish``: cut this release; ``reuse``:
    HEAD is already tagged, rebuild/re-publish it; ``noop``: a newer tag
    already includes this commit), the plain ``version``, the ``tag``
    (``v<version>``), ``needs_commit`` (whether ``VERSION`` must be rewritten
    and committed), and a human-readable ``reason``.
    """
    if head_tag:
        version = format_version(parse_version(head_tag))
        return {
            "action": "reuse",
            "version": version,
            "tag": f"v{version}",
            "needs_commit": False,
            "reason": f"HEAD already tagged {head_tag}",
        }
    if covered:
        version = format_version(parse_version(latest_tag))
        return {
            "action": "noop",
            "version": version,
            "tag": f"v{version}",
            "needs_commit": False,
            "reason": "the latest tag already includes this commit",
        }
    code = parse_version(code_version)
    latest = parse_version(latest_tag) if latest_tag else None
    if latest is None:
        version = code
        reason = "no tag history; start from the committed VERSION"
        needs_commit = False
    elif code > latest:
        version = code
        reason = "VERSION exceeds the latest tag (manual major/minor bump)"
        needs_commit = False
    else:
        version = bump_patch(latest)
        reason = "patch increment over the latest tag"
        needs_commit = code != version
    return {
        "action": "publish",
        "version": format_version(version),
        "tag": f"v{format_version(version)}",
        "needs_commit": needs_commit,
        "reason": reason,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve the next release version for a push to main."
    )
    parser.add_argument("--code", required=True, help="committed VERSION file contents")
    parser.add_argument(
        "--latest-tag", default="", help="highest v* tag in the repo, empty if none"
    )
    parser.add_argument(
        "--head-tag", default="", help="v* tag pointing at HEAD, empty if none"
    )
    parser.add_argument(
        "--covered",
        action="store_true",
        help="the latest tag's commit already descends from HEAD",
    )
    args = parser.parse_args(argv)
    try:
        decision = resolve_release(args.code, args.latest_tag, args.head_tag, args.covered)
    except InvalidVersion as exc:
        print(f"next_version: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
