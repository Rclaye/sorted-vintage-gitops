#!/usr/bin/env bash
# What a pull request changes in prod (prod-gate, ADR-0002): render every prod overlay at the
# pull request's base and head and compare. A change to a shared base/, a component or anything
# else an overlay pulls in shows up here, not only a file under overlays/prod/.
#   usage: scripts/prod-changes.sh BASE_SHA HEAD_SHA
# Prints each prod overlay whose rendered manifests differ, one per line; prints nothing when
# prod is unchanged. Fails if an overlay that exists does not render.
# Needs kustomize on PATH, or KUSTOMIZE set to another command (e.g. "kubectl kustomize").
set -euo pipefail
head="$2"
# Compare with where the branch started, as `git diff BASE...HEAD` does, so changes merged to
# main since then are not counted as this pull request's.
base="$(git merge-base "$1" "$2")"
build="${KUSTOMIZE:-kustomize build}"
cd "$(git rev-parse --show-toplevel)"

work="$(mktemp -d)"
trap 'git worktree remove --force "$work/base" >/dev/null 2>&1 || true; git worktree remove --force "$work/head" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
git worktree add --quiet --detach "$work/base" "$base"
git worktree add --quiet --detach "$work/head" "$head"

overlays() { (cd "$1" && ls -d services/*/overlays/prod platform/*/overlays/prod 2>/dev/null || true); }
render() {
  if [ -f "$1/$2/kustomization.yaml" ]; then
    (cd "$1" && $build "$2")
  fi
}

{ overlays "$work/base"; overlays "$work/head"; } | sort -u | while read -r dir; do
  a="$(render "$work/base" "$dir")"
  b="$(render "$work/head" "$dir")"
  if [ "$a" != "$b" ]; then echo "$dir"; fi
done
