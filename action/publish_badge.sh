#!/usr/bin/env bash
# Commit a shields.io endpoint JSON to a branch so a README badge can point at it:
#   https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/OWNER/REPO/BRANCH/reprocheck-badge.json
# usage: publish_badge.sh BADGE.json BRANCH
# Needs contents: write. Only runs when the workflow author sets `badge-branch`.
set -euo pipefail

badge="$1"
branch="$2"
repo_url="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
work="$(mktemp -d)"

if git ls-remote --exit-code --heads "$repo_url" "$branch" >/dev/null 2>&1; then
  git clone --quiet --depth 1 --branch "$branch" "$repo_url" "$work"
else
  git init --quiet "$work"
  git -C "$work" checkout --quiet --orphan "$branch"
  git -C "$work" remote add origin "$repo_url"
fi

cp "$badge" "$work/reprocheck-badge.json"
git -C "$work" config user.name "reprocheck[bot]"
git -C "$work" config user.email "reprocheck@users.noreply.github.com"
git -C "$work" add reprocheck-badge.json
if git -C "$work" diff --cached --quiet; then
  echo "badge unchanged"
  exit 0
fi
git -C "$work" commit --quiet -m "Update ReproCheck badge"
git -C "$work" push --quiet origin "HEAD:refs/heads/${branch}"
echo "badge published to ${branch}"
