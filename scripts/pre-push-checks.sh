#!/usr/bin/env bash
# Run after the existing privacy checks. Git supplies the refs on stdin.
set -euo pipefail

check_package() (
  set -euo pipefail
  local sha=$1 scratch
  scratch=$(mktemp -d)
  trap 'rm -rf "$scratch"' EXIT
  echo "Testing the package from $sha"
  git archive "$sha" | tar -xf - -C "$scratch"
  # Tests create independent repositories. Keep the parent hook out of them.
  unset $(git rev-parse --local-env-vars)
  unset PYTHONPATH VIRTUAL_ENV
  cd "$scratch"
  uv venv --python 3.13 .venv
  export PATH="$scratch/.venv/bin:$PATH"
  uv pip install --python .venv/bin/python --no-deps .
  python -m unittest discover -s tests
)

while read -r local_ref oid remote_ref old_oid; do
  [[ "$oid" =~ ^0+$ ]] && continue
  case "$remote_ref" in
    refs/heads/*)
      # Test the outgoing commit, including packaging, without unrelated edits.
      check_package "$oid" </dev/null
      ;;
    refs/tags/*)
      bash scripts/check-ci.sh --release "$oid" </dev/null
      ;;
  esac
done
