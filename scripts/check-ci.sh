#!/usr/bin/env bash
# Wait for the exact push, or verify a full cross-platform run before tagging.
set -euo pipefail
event=push
if [[ ${1:-} == --release ]]; then
  event=workflow_dispatch
  shift
fi
sha=$(git rev-parse --verify "${1:-HEAD}^{commit}")
for attempt in {1..12}; do
  run=$(gh run list --workflow ci.yml --event "$event" --commit "$sha" --limit 1 \
    --json databaseId --jq '.[0].databaseId // empty')
  [[ -n "$run" || "$event" == workflow_dispatch ]] && break
  sleep 5
done
if [[ -z "$run" ]]; then
  echo "No $event CI run for $sha." >&2
  if [[ "$event" == workflow_dispatch ]]; then
    echo "Dispatch ci.yml on the release branch before tagging." >&2
  fi
  exit 1
fi

gh run watch "$run" --exit-status --compact --interval 10
# Require actual successful jobs. A skipped job cannot certify a release.
gh run view "$run" --json headSha,conclusion,jobs,url | jq -er \
  --arg sha "$sha" --arg event "$event" '
  (["ubuntu-latest / Python 3.11", "ubuntu-latest / Python 3.13"] +
  (if $event == "workflow_dispatch" then
     ["windows-latest / Python 3.11", "windows-latest / Python 3.13", "macos-latest / Python 3.13"]
   else [] end)) as $required |
  if .headSha == $sha and .conclusion == "success" and
     ($required - [.jobs[] | select(.conclusion == "success") | .name] | length == 0)
  then "CI verified for \($sha) at \(.url)"
  else error("Missing successful checks for \($sha) at \(.url)") end'
