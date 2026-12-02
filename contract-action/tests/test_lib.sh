#!/usr/bin/env bash
# Unit tests for contract-action/lib.sh (SCT-5.5 / #7400).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=contract-action/lib.sh
. "${ROOT}/lib.sh"

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# Assert two strings are equal.
#
# Args: $1 — label, $2 — expected, $3 — actual.
eq() {
  [[ "$2" == "$3" ]] || fail "$1: expected [$2], got [$3]"
}

# The generic helpers come from pact-action/lib.sh.
eq "bool" "true" "$(bool_input record TRUE)"
eq "lines" $'contracts\napi/contracts' "$(input_lines $'  contracts \n\n api/contracts')"

# profile_input
for profile in "" strict balanced lenient; do
  profile_input "${profile}" >/dev/null || fail "profile [${profile}] must be accepted"
done
if out="$(profile_input loose)"; then fail "profile loose must be refused"; fi
eq "profile refusal" "input 'profile' must be strict, balanced or lenient (got: loose)" "${out}"

# verdict_for_code
eq "verdict 0" passed "$(verdict_for_code 0)"
eq "verdict 9" failed "$(verdict_for_code 9)"
eq "verdict 8" unchecked "$(verdict_for_code 8)"
eq "verdict 1" error "$(verdict_for_code 1)"
eq "verdict 2" error "$(verdict_for_code 2)"

# explain_code names the exit code for every non-zero outcome.
for code in 9 8 1 2 3; do
  grep -q "exit ${code}" <<<"$(explain_code "${code}")" || fail "explain ${code}: $(explain_code "${code}")"
done

# comment_key
eq "key default" "contract-test" "$(comment_key "")"
eq "key id" "contract-test:web-app" "$(comment_key web-app)"
eq "key unsafe" "contract-test:a-b-c" "$(comment_key 'a -->b c')"

# render_comment: the CLI's report, the context line, the exit's meaning and the messages.
report="${ROOT}/tests/fixtures/failed-report.md"
errors="${TMP}/errors"
printf 'contracts/pets.contract.yaml: the saved contract differs\n' >"${errors}"
body="$(render_comment 9 "${report}" "${errors}" 0123456789abcdef 2.1.0-draft strict '`contracts`')"
grep -qxF "### Contract tests: failed" <<<"${body}" || fail "heading: ${body}"
grep -qF -- '- `contracts/pets.contract.yaml` › #2 get one pet › response.body.schema' <<<"${body}" ||
  fail "the failing case must be listed: ${body}"
grep -qxF '_Suite: `contracts` · commit `0123456789ab` · version `2.1.0-draft` · profile `strict`_' <<<"${body}" ||
  fail "context line: ${body}"
grep -q "A case failed\*\* (exit 9)" <<<"${body}" || fail "exit meaning: ${body}"
grep -q "the saved contract differs" <<<"${body}" || fail "messages: ${body}"

# A pass: no exit sentence, no messages, no version or profile when not given.
: >"${errors}"
printf '### Contract tests: passed\n' >"${TMP}/passed.md"
body="$(render_comment 0 "${TMP}/passed.md" "${errors}" "" "" "" '`contracts`')"
eq "passed body" $'### Contract tests: passed\n\n_Suite: `contracts`_' "${body}"

# No report (the CLI stopped first): still a heading.
: >"${TMP}/empty.md"
printf 'No contract files under contracts\n' >"${errors}"
body="$(render_comment 2 "${TMP}/empty.md" "${errors}" abc "" "" '`contracts`')"
grep -qxF "### Contract tests: could not run" <<<"${body}" || fail "no-report heading: ${body}"
grep -q "No contract files under contracts" <<<"${body}" || fail "no-report messages"

echo "test_lib: ok"
