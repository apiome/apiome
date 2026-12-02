#!/usr/bin/env bash
# Run all contract-action shell tests (SCT-5.5 / #7400).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "${ROOT}"

fail=0
for t in tests/test_*.sh; do
  echo "==> ${t}"
  if bash "${t}"; then
    echo "OK ${t}"
  else
    echo "FAIL ${t}" >&2
    fail=1
  fi
done

if [[ "${fail}" -ne 0 ]]; then
  echo "contract-action tests failed" >&2
  exit 1
fi
echo "All contract-action tests passed"
