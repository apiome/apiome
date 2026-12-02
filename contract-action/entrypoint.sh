#!/usr/bin/env bash
# apiome/contract-action entrypoint (SCT-5.5 / #7400).
#
# Runs `apiome contract test` for a GitHub Actions job: the repository's contract files (`path`,
# default `contracts`), or saved contracts on the server (`contracts`, or every saved contract of
# `project`). It writes a JUnit file for the upload step, appends the result to the job summary,
# keeps one sticky PR comment with the same text, and exits with the CLI's code:
#
#   0 passed · 9 a case failed · 8 a case was unchecked (with fail-on-unchecked)
#   1 a contract could not run · 2 a usage, input or credential problem
#
# Input problems are refused here with the reason, before anything is sent, and exit 2.
#
# Env (set by action.yml from the inputs):
#   INPUT_PATH               contract files or folders, one per line (default: contracts)
#   INPUT_CONTRACTS          saved contracts' handles, one per line (instead of path)
#   INPUT_PROJECT            run every saved contract of this project (instead of path)
#   INPUT_VERSION            check this version instead of each contract's policy
#   INPUT_PROFILE            strict | balanced | lenient instead of each contract's own
#   INPUT_FAIL_ON_UNCHECKED  true | false
#   INPUT_RECORD             true | false — store a run of each file's saved contract
#   INPUT_JUNIT              the JUnit file to write, relative to the workspace
#   INPUT_API_KEY            API key; empty reads APIOME_API_KEY
#   INPUT_TENANT             workspace slug or id; empty reads APIOME_TENANT_ID
#   INPUT_BASE_URL           REST base URL; empty reads APIOME_BASE_URL, else https://api.apiome.dev
#   INPUT_COMMIT             the commit stored runs name (action.yml: the PR's head commit)
#   INPUT_COMMENT            true | false
#   INPUT_COMMENT_ID         optional sticky-comment key
#   INPUT_GITHUB_TOKEN       token for the sticky comment
#   PR_NUMBER                the pull request's number (empty outside a pull request)
#   BUILD_URL                link to this workflow run, named by stored runs
#   GITHUB_WORKSPACE, GITHUB_OUTPUT, GITHUB_STEP_SUMMARY  set by the runner
#   APIOME_BIN               CLI binary (default: apiome) — override in tests
#   STICKY_BIN               sticky-comment script (default: diff-action/sticky_comment.sh)

set -uo pipefail

ACTION_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=contract-action/lib.sh
. "${ACTION_DIR}/lib.sh"

APIOME_BIN="${APIOME_BIN:-apiome}"
# The sticky-comment upsert is diff-action's, as pact-action's is.
STICKY_BIN="${STICKY_BIN:-${ACTION_DIR}/../diff-action/sticky_comment.sh}"
WORKSPACE="${GITHUB_WORKSPACE:-$(pwd)}"
# The exit code of a usage problem, as the CLI's.
EXIT_USAGE=2

# Print a GitHub error annotation and exit 2 (the CLI's code for a usage problem).
#
# Args: $* — the reason.
refuse() {
  echo "::error::contract-action: $*"
  set_output exit-code "${EXIT_USAGE}"
  set_output verdict error
  exit "${EXIT_USAGE}"
}

# ---------------------------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------------------------

paths=()
while IFS= read -r line; do paths+=("${line}"); done < <(input_lines "${INPUT_PATH:-}")
handles=()
while IFS= read -r line; do handles+=("${line}"); done < <(input_lines "${INPUT_CONTRACTS:-}")
PROJECT="$(input_lines "${INPUT_PROJECT:-}")"
VERSION="$(input_lines "${INPUT_VERSION:-}")"
PROFILE="$(input_lines "${INPUT_PROFILE:-}")"

FAIL_ON_UNCHECKED="$(bool_input fail-on-unchecked "${INPUT_FAIL_ON_UNCHECKED:-false}")" || refuse "${FAIL_ON_UNCHECKED}"
RECORD="$(bool_input record "${INPUT_RECORD:-false}")" || refuse "${RECORD}"
COMMENT="$(bool_input comment "${INPUT_COMMENT:-true}")" || refuse "${COMMENT}"
reason="$(profile_input "${PROFILE}")" || refuse "${reason}"

if [[ ${#handles[@]} -gt 0 && -n "${PROJECT}" ]]; then
  refuse "give 'contracts' (saved contracts by handle) or 'project' (every saved contract of a project), not both"
fi
SAVED=false
if [[ ${#handles[@]} -gt 0 || -n "${PROJECT}" ]]; then
  SAVED=true
  [[ ${#paths[@]} -eq 0 ]] ||
    refuse "give 'path' (contract files in the repository) or 'contracts' / 'project' (saved contracts), not both"
  [[ "${RECORD}" != "true" ]] ||
    refuse "'record' stores a run of a contract file's saved contract; a saved contract's run is stored already"
else
  [[ ${#paths[@]} -gt 0 ]] || paths=(contracts)
  for path in "${paths[@]}"; do
    [[ -e "${WORKSPACE}/${path}" || -e "${path}" ]] ||
      refuse "contract path not found: ${path} — keep the contract files beside the code, such as contracts/*.contract.yaml, and check out the repository before this step"
  done
fi

API_KEY="${INPUT_API_KEY:-${APIOME_API_KEY:-}}"
TENANT="${INPUT_TENANT:-${APIOME_TENANT_ID:-}}"
BASE_URL="${INPUT_BASE_URL:-${APIOME_BASE_URL:-https://api.apiome.dev}}"
[[ -n "${API_KEY}" ]] ||
  refuse "input 'api-key' is required (or set APIOME_API_KEY): an Apiome API key with the" \
    "'CI: contract tests' preset — pass it from a repository secret"
[[ -n "${TENANT}" ]] || refuse "input 'tenant' is required (or set APIOME_TENANT_ID): your workspace's slug"
case "${BASE_URL}" in
  http://* | https://*) ;;
  *) refuse "input 'base-url' must be an http(s) URL (got: ${BASE_URL})" ;;
esac

JUNIT="${INPUT_JUNIT:-apiome-contract-tests.xml}"
case "${JUNIT}" in
  /*) ;;
  *) JUNIT="${WORKSPACE}/${JUNIT}" ;;
esac

# The CLI reads its credentials from the environment, so the key never appears on a command line.
export APIOME_API_KEY="${API_KEY}" APIOME_TENANT_ID="${TENANT}" APIOME_BASE_URL="${BASE_URL}"
# A checked-out repository may carry a committed .env; the action's inputs must win.
export APIOME_LOAD_DOTENV=0

args=(contract test)
if [[ "${SAVED}" == "true" ]]; then
  if [[ -n "${PROJECT}" ]]; then
    args+=(--all --project "${PROJECT}")
    SUITE="every saved contract of \`${PROJECT}\`"
  else
    for handle in "${handles[@]}"; do args+=(--contract "${handle}"); done
    SUITE="saved contracts $(printf '`%s` ' "${handles[@]}")"
    SUITE="${SUITE% }"
  fi
else
  args+=("${paths[@]}")
  SUITE="$(printf '`%s` ' "${paths[@]}")"
  SUITE="${SUITE% }"
fi
[[ -z "${VERSION}" ]] || args+=(--version "${VERSION}")
[[ -z "${PROFILE}" ]] || args+=(--profile "${PROFILE}")
[[ "${FAIL_ON_UNCHECKED}" != "true" ]] || args+=(--fail-on-unchecked)
[[ "${RECORD}" != "true" ]] || args+=(--record)
# A stored run (record, or a saved contract) names the commit and links the build.
if [[ "${RECORD}" == "true" || "${SAVED}" == "true" ]]; then
  [[ -z "${INPUT_COMMIT:-}" ]] || args+=(--commit "${INPUT_COMMIT}")
  [[ -z "${BUILD_URL:-}" ]] || args+=(--build-url "${BUILD_URL}")
fi
args+=(--junit "${JUNIT}" --format md)

# ---------------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------------

REPORT="${WORKSPACE}/apiome-contract-test.md"
BODY="${WORKSPACE}/apiome-contract-comment.md"
ERRORS="$(mktemp)"
trap 'rm -f "${ERRORS}"' EXIT
rm -f "${JUNIT}"

echo "contract-action: apiome ${args[*]}"
# Relative contract paths and the labels the report shows are read from the workspace.
(cd "${WORKSPACE}" && "${APIOME_BIN}" "${args[@]}") >"${REPORT}" 2>"${ERRORS}"
code=$?
cat "${REPORT}"
# The JUnit notice is the CLI telling a terminal where the file went; the step's outputs say it.
filtered="$(grep -v '^Wrote the JUnit report to ' "${ERRORS}" || true)"
printf '%s' "${filtered}" >"${ERRORS}"
if [[ -s "${ERRORS}" ]]; then
  cat "${ERRORS}" >&2
fi

render_comment "${code}" "${REPORT}" "${ERRORS}" "${INPUT_COMMIT:-}" "${VERSION}" "${PROFILE}" "${SUITE}" >"${BODY}"

set_output exit-code "${code}"
set_output verdict "$(verdict_for_code "${code}")"
set_output report-path "${REPORT}"
set_output comment-path "${BODY}"
if [[ -f "${JUNIT}" ]]; then
  set_output junit-path "${JUNIT}"
fi

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  cat "${BODY}" >>"${GITHUB_STEP_SUMMARY}"
fi

# ---------------------------------------------------------------------------------------------
# Sticky PR comment (pull requests only)
# ---------------------------------------------------------------------------------------------

if [[ "${COMMENT}" == "true" ]]; then
  if [[ -z "${PR_NUMBER:-}" ]]; then
    echo "contract-action: not a pull request; no comment posted"
  else
    key="$(comment_key "${INPUT_COMMENT_ID:-}")"
    # A failed comment is reported but never changes the step's result.
    if ! STICKY_MARKER="<!-- apiome-contract-action:${key} -->" STICKY_SECTION="" \
      GITHUB_TOKEN="${INPUT_GITHUB_TOKEN:-}" PR_NUMBER="${PR_NUMBER}" \
      "${STICKY_BIN}" "${BODY}"; then
      echo "::warning::contract-action: could not update the pull-request comment; the result is in the job summary"
    fi
  fi
fi

if [[ "${code}" -ne 0 ]]; then
  echo "::error::contract-action: apiome contract test exited ${code} — $(verdict_for_code "${code}")"
fi
exit "${code}"
