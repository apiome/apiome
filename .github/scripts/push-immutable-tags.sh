#!/usr/bin/env bash
#
# Push image tags without ever overwriting a release (version) tag (RMK-42, #7766; used by
# .github/workflows/apiome-mock.yml).
#
# Usage: push-immutable-tags.sh <immutable-ref | ""> <moving-ref>...
#
#   <immutable-ref>  A version tag. It is pushed only when the registry does not have it yet; when it
#                    does, a warning is written and only the moving refs are pushed. Pass "" for none.
#   <moving-ref>...  Tags that may move (`latest`, `develop`) or are unique by construction (the sha).
#
# A registry that cannot be asked (network, auth) fails the script: "unknown" must not read as
# "absent". Pushing itself is docker-push-with-retry.sh, from the same directory.

set -euo pipefail

immutable="${1?usage: push-immutable-tags.sh <immutable-ref|\"\"> <moving-ref>...}"
shift
refs=("$@")

if [ -n "$immutable" ]; then
  if answer="$(docker manifest inspect "$immutable" 2>&1)"; then
    echo "::warning::${immutable} is already published and is not overwritten. Bump the version to release this build."
  elif grep -qiE 'no such manifest|manifest unknown|not found' <<<"$answer"; then
    refs=("$immutable" ${refs[@]+"${refs[@]}"})
  else
    echo "Could not ask the registry about ${immutable}:" >&2
    printf '%s\n' "$answer" >&2
    exit 1
  fi
fi

if [ "${#refs[@]}" -eq 0 ]; then
  echo "Nothing to push."
  exit 0
fi

exec bash "$(dirname "${BASH_SOURCE[0]}")/docker-push-with-retry.sh" "${refs[@]}"
