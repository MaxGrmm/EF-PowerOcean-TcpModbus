#!/usr/bin/env bash
# Waits until Validate has passed on a commit; fails if it did not pass.
# Usage: wait_for_validate.sh SHA (needs GH_TOKEN and GITHUB_REPOSITORY)
set -euo pipefail

sha=$1
interval=${POLL_SECONDS:-15}

# 80 polls of 15 seconds: 20 minutes, longer than any Validate job may take.
for ((poll = 0; poll < 80; poll++)); do
  # "success", or "completed" for a finished run that did not pass.
  runs=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/validate.yml/runs?head_sha=$sha" \
    --jq '.workflow_runs[] | if .conclusion == "success" then "success" else .status end') || runs=unavailable

  if grep -qx success <<<"$runs"; then
    echo "Validate passed on $sha."
    exit 0
  fi
  # No run yet, or one still going: keep waiting.
  if [ -n "$runs" ] && ! grep -qvx completed <<<"$runs"; then
    echo "::error::Validate did not pass on $sha."
    exit 1
  fi
  echo "Waiting for Validate on $sha."
  sleep "$interval"
done

echo "::error::No finished Validate run on $sha after waiting."
exit 1
