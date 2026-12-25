"""Tests for the CI release-version rules in ``scripts/next_version.py``."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_next_version():
    path = ROOT / "scripts" / "next_version.py"
    spec = importlib.util.spec_from_file_location("next_version", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


next_version = _load_next_version()


def _fields(decision: dict) -> dict:
    return {key: decision[key] for key in ("action", "version", "tag", "needs_commit")}


def test_no_tag_history_starts_at_committed_version():
    decision = next_version.resolve_release("0.0.1")
    assert _fields(decision) == {
        "action": "publish",
        "version": "0.0.1",
        "tag": "v0.0.1",
        "needs_commit": False,
    }


def test_merge_after_release_increments_patch():
    decision = next_version.resolve_release("0.0.1", latest_tag="v0.0.1")
    assert _fields(decision) == {
        "action": "publish",
        "version": "0.0.2",
        "tag": "v0.0.2",
        "needs_commit": True,
    }


def test_patch_bump_always_rewrites_the_version_file():
    # Stale code (e.g. the file was never written back after a race) is
    # corrected upward, so the committed file still needs the bump commit.
    decision = next_version.resolve_release("0.0.1", latest_tag="v0.0.5")
    assert _fields(decision) == {
        "action": "publish",
        "version": "0.0.6",
        "tag": "v0.0.6",
        "needs_commit": True,
    }


def test_patch_increment_does_not_roll_into_minor():
    decision = next_version.resolve_release("0.0.9", latest_tag="v0.0.9")
    assert decision["version"] == "0.0.10"
    assert decision["tag"] == "v0.0.10"


def test_manual_minor_bump_ships_as_written():
    decision = next_version.resolve_release("0.3.0", latest_tag="v0.2.7")
    assert _fields(decision) == {
        "action": "publish",
        "version": "0.3.0",
        "tag": "v0.3.0",
        "needs_commit": False,
    }


def test_manual_major_bump_ships_as_written():
    decision = next_version.resolve_release("1.0.0", latest_tag="v0.2.7")
    assert _fields(decision) == {
        "action": "publish",
        "version": "1.0.0",
        "tag": "v1.0.0",
        "needs_commit": False,
    }


def test_tagged_head_reuses_its_tag():
    decision = next_version.resolve_release("0.0.2", latest_tag="v0.0.2", head_tag="v0.0.2")
    assert _fields(decision) == {
        "action": "reuse",
        "version": "0.0.2",
        "tag": "v0.0.2",
        "needs_commit": False,
    }


def test_superseded_commit_is_a_noop():
    decision = next_version.resolve_release(
        "0.0.1", latest_tag="v0.0.2", covered=True
    )
    assert _fields(decision) == {
        "action": "noop",
        "version": "0.0.2",
        "tag": "v0.0.2",
        "needs_commit": False,
    }


def test_head_tag_wins_over_covered_flag():
    decision = next_version.resolve_release(
        "0.0.3", latest_tag="v0.0.4", head_tag="v0.0.3", covered=True
    )
    assert decision["action"] == "reuse"
    assert decision["version"] == "0.0.3"


@pytest.mark.parametrize("bad", ["", "dev", "1.0", "v1.2.x", "1.0.0.0"])
def test_invalid_versions_are_rejected(bad):
    with pytest.raises(next_version.InvalidVersion):
        next_version.resolve_release(bad)


def test_invalid_latest_tag_is_rejected():
    with pytest.raises(next_version.InvalidVersion):
        next_version.resolve_release("0.0.1", latest_tag="vee")


def test_cli_prints_json_decision(capsys):
    assert next_version.main(
        ["--code", "0.0.1", "--latest-tag", "v0.0.1"]
    ) == 0
    decision = json.loads(capsys.readouterr().out)
    assert decision["action"] == "publish"
    assert decision["version"] == "0.0.2"


def test_cli_reports_invalid_version(capsys):
    assert next_version.main(["--code", "nope"]) == 2
    assert "invalid semver" in capsys.readouterr().err
