#!/usr/bin/env bash
# Recover the build version when resolve-version's outputs are missing.
#
# "Re-run failed jobs" replays only the failed jobs, and outputs from upstream
# jobs that already succeeded can then arrive empty (run 51840500428 attempt 4:
# the macOS build got version="" after resolve-version timed out waiting for a
# runner and only the build was replayed). Build/release jobs call this after
# checkout when an output is empty to rebuild the decision from tag state: on a
# push to main, resolve-version published before the builds started, so the
# release is the lowest v* tag whose commit covers this run's head — it points
# at the head commit itself (tag-in-place or reuse) or at the VERSION bump
# commit pushed directly after it. A tag further down main's history belongs to
# a later release (this run was a no-op), so publish stays false. Build-only
# events (PR, dispatch) rebuild the dev-stamp convention.
#
# Run from a checkout of the run's commit:
#   scripts/ci_build_version.sh <event_name> <git_ref> [dispatch-version] [run-sha]
# Appends version=, tag=, and publish= lines to $GITHUB_OUTPUT.
set -euo pipefail

usage="usage: scripts/ci_build_version.sh <event_name> <git_ref> [dispatch-version] [run-sha]"
EVENT="${1:?${usage}}"
REF="${2:?${usage}}"
INPUT_VERSION="${3:-}"
SHA="${4:-${GITHUB_SHA:-}}"

if [ "$EVENT" = "push" ] && [ "$REF" = "refs/heads/main" ]; then
  : "${SHA:?set GITHUB_SHA or pass the run head sha as argument 4 to recover the release tag}"
  # actions/checkout fetches a single shallow commit by default and does not
  # fetch tags; deepen and pull tags so containment can be tested.
  if [ "$(git rev-parse --is-shallow-repository)" = "true" ]; then
    git fetch --quiet --unshallow --tags origin
  else
    git fetch --quiet --tags origin
  fi
  # Lowest tag covering the run head: the release cut from this commit. Tags
  # from later releases also cover it and sort above.
  tag="$(git tag --contains "$SHA" --sort=v:refname | head -n1)"
  if [ -z "$tag" ]; then
    echo "::error::no v* tag covers ${SHA}; resolve-version never published a release for this run. Use 'Re-run all jobs' so it replays its outputs."
    exit 1
  fi
  tag_commit="$(git rev-list -n 1 "$tag")"
  if [ "$tag_commit" = "$SHA" ] \
    || [ "$(git rev-parse --quiet --verify "${tag_commit}^" || true)" = "$SHA" ]; then
    publish=true
  else
    publish=false
  fi
  printf 'version=%s\ntag=%s\npublish=%s\n' "${tag#v}" "$tag" "$publish" >> "${GITHUB_OUTPUT:-/dev/null}"
else
  printf 'version=%s\ntag=\npublish=false\n' "${INPUT_VERSION:-0.0.0-dev+$(git rev-parse --short HEAD)}" >> "${GITHUB_OUTPUT:-/dev/null}"
fi
