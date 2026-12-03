#!/usr/bin/env bash
# Check what the contract-action workflow's two fixture runs produced (SCT-5.5 / #7400): the
# passing suite passed, and the failing contract failed the step with exit 9, a comment that
# lists the failing case, and a JUnit file with a failure in it. Both suites hold schema cases
# (SCT-9.7 / #7482): payloads checked against a schema, one of them read from a file.
#
# Env (from the two action steps):
#   PASS_OUTCOME, PASS_CODE, PASS_VERDICT, PASS_JUNIT
#   FAIL_OUTCOME, FAIL_CODE, FAIL_VERDICT, FAIL_JUNIT, FAIL_COMMENT
set -euo pipefail

errors=0
# Record a failed expectation without stopping, so one run shows every problem.
#
# Args: $* — what was wrong.
problem() {
  echo "::error::fixture check: $*"
  errors=$((errors + 1))
}

[[ "${PASS_OUTCOME:-}" == "success" ]] || problem "the passing suite's step ended ${PASS_OUTCOME:-?}"
[[ "${PASS_CODE:-}" == "0" ]] || problem "the passing suite exited ${PASS_CODE:-?}, expected 0"
[[ "${PASS_VERDICT:-}" == "passed" ]] || problem "the passing suite's verdict is ${PASS_VERDICT:-?}"
if [[ -f "${PASS_JUNIT:-}" ]]; then
  grep -q 'name="#1 Get one pet"' "${PASS_JUNIT}" || problem "the passing JUnit file has no test for the case"
  grep -q 'name="#1 The Rex fixture"' "${PASS_JUNIT}" || problem "the passing JUnit file has no test for the payload file"
  grep -q 'name="#2 A pet without a name"' "${PASS_JUNIT}" ||
    problem "the passing JUnit file has no test for the negative payload"
  if grep -q '<failure' "${PASS_JUNIT}"; then problem "the passing JUnit file has a failure"; fi
else
  problem "the passing suite wrote no JUnit file"
fi

[[ "${FAIL_OUTCOME:-}" == "failure" ]] || problem "a failing contract must fail the step (it ended ${FAIL_OUTCOME:-?})"
[[ "${FAIL_CODE:-}" == "9" ]] || problem "the failing suite exited ${FAIL_CODE:-?}, expected 9"
[[ "${FAIL_VERDICT:-}" == "failed" ]] || problem "the failing suite's verdict is ${FAIL_VERDICT:-?}"
if [[ -f "${FAIL_COMMENT:-}" ]]; then
  grep -q '^### Contract tests: failed' "${FAIL_COMMENT}" || problem "the comment does not say the suite failed"
  grep -q '^\*\*Failures\*\*' "${FAIL_COMMENT}" || problem "the comment has no Failures list"
  grep -q '› #2 Get a pet whose id is text ›' "${FAIL_COMMENT}" ||
    problem "the comment does not list the failing case"
  grep -q '› #3 A pet payload whose id is text › payload.schema' "${FAIL_COMMENT}" ||
    problem "the comment does not list the failing payload"
  if grep -q '› #1 Get one pet ›' "${FAIL_COMMENT}"; then problem "the comment lists a passing case as failing"; fi
  echo "---- the comment the failing run posts ----"
  cat "${FAIL_COMMENT}"
else
  problem "the failing suite wrote no comment text"
fi
if [[ -f "${FAIL_JUNIT:-}" ]]; then
  grep -q '<failure' "${FAIL_JUNIT}" || problem "the failing JUnit file has no failure"
else
  problem "the failing suite wrote no JUnit file"
fi

if [[ "${errors}" -gt 0 ]]; then
  exit 1
fi
echo "fixture check: ok"
