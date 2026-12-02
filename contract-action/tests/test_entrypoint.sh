#!/usr/bin/env bash
# Tests for contract-action/entrypoint.sh (SCT-5.5 / #7400): the CLI arguments each input sends,
# the credentials in the environment, exit-code propagation (0 / 9 / 8 / 1 / 2), every refusal,
# the outputs, the job summary and the sticky PR comment — which lists the failing cases.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

BIN="${TMP}/bin"
mkdir -p "${BIN}"
FAILED_REPORT="${ROOT}/tests/fixtures/failed-report.md"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# Write the stub CLI: it logs its arguments (one per line), the APIOME_* env and its working
# folder, writes a JUnit file where --junit says, prints the file `$2` to stdout and `$3` to
# stderr, and exits with `$1`.
#
# Args: $1 — exit code, $2 — stdout file (empty for none), $3 — stderr text (optional).
install_cli_stub() {
  cat >"${BIN}/apiome" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$@" >"\${ARGS_LOG}"
env | grep -E '^APIOME_(API_KEY|TENANT_ID|BASE_URL|LOAD_DOTENV)=' | sort >"\${ENV_LOG}"
pwd >"\${CWD_LOG}"
while [[ \$# -gt 0 ]]; do
  if [[ "\$1" == "--junit" ]]; then printf '<testsuites/>\n' >"\$2"; fi
  shift
done
[[ -z "$2" ]] || cat "$2"
echo "Wrote the JUnit report to somewhere" >&2
[[ -z "${3:-}" ]] || printf '%s\n' "${3:-}" >&2
exit $1
EOF
  chmod +x "${BIN}/apiome"
}

# Write the stub sticky-comment script: it logs its marker, PR number, token and body.
#
# Args: $1 — exit code it returns.
install_sticky_stub() {
  cat >"${BIN}/sticky.sh" <<EOF
#!/usr/bin/env bash
{
  echo "marker=\${STICKY_MARKER}"
  echo "section=\${STICKY_SECTION}"
  echo "pr=\${PR_NUMBER}"
  echo "token=\${GITHUB_TOKEN}"
  cat "\$1"
} >"\${STICKY_LOG}"
exit $1
EOF
  chmod +x "${BIN}/sticky.sh"
}

# Reset the environment to a pull-request run over contracts/ with every input valid.
reset_env() {
  local ws="${TMP}/ws"
  rm -rf "${ws}"
  mkdir -p "${ws}/contracts" "${ws}/api/contracts"
  printf 'format: apiome.contract/v1\n' >"${ws}/contracts/pets.contract.yaml"
  for var in $(env | grep -oE '^(INPUT_[A-Z_]+|APIOME_[A-Z_]+)' || true); do unset "${var}"; done
  export GITHUB_WORKSPACE="${ws}"
  export GITHUB_OUTPUT="${TMP}/output"
  export GITHUB_STEP_SUMMARY="${TMP}/summary"
  export GITHUB_REPOSITORY=acme/web
  export ARGS_LOG="${TMP}/args"
  export ENV_LOG="${TMP}/env"
  export CWD_LOG="${TMP}/cwd"
  export STICKY_LOG="${TMP}/sticky"
  export APIOME_BIN="${BIN}/apiome"
  export STICKY_BIN="${BIN}/sticky.sh"
  export PR_NUMBER=42
  export BUILD_URL=https://github.com/acme/web/actions/runs/7
  export INPUT_API_KEY=secret-key
  export INPUT_TENANT=acme
  export INPUT_COMMIT=0123456789abcdef
  export INPUT_FAIL_ON_UNCHECKED=false
  export INPUT_RECORD=false
  export INPUT_COMMENT=true
  export INPUT_JUNIT=apiome-contract-tests.xml
  export INPUT_GITHUB_TOKEN=gh-token
  rm -f "${ARGS_LOG}" "${ENV_LOG}" "${CWD_LOG}" "${STICKY_LOG}" "${GITHUB_OUTPUT}" "${GITHUB_STEP_SUMMARY}"
  printf '### Contract tests: passed\n\n1 contract · 1 case: 1 passed\n' >"${TMP}/passed.md"
  install_cli_stub 0 "${TMP}/passed.md"
  install_sticky_stub 0
}

OUT=""
CODE=0
# Run the entrypoint, capturing its combined output in OUT and its exit code in CODE.
run() {
  set +e
  OUT="$(bash "${ROOT}/entrypoint.sh" 2>&1)"
  CODE=$?
  set -e
}

# Assert the CLI was called with exactly these arguments.
#
# Args: the expected arguments.
expect_args() {
  local expected
  expected="$(printf '%s\n' "$@")"
  [[ "$(cat "${ARGS_LOG}")" == "${expected}" ]] ||
    fail "CLI arguments:\n--- expected\n${expected}\n--- got\n$(cat "${ARGS_LOG}")"
}

# Assert the run was refused before the CLI ran.
#
# Args: $1 — text the refusal must contain.
expect_refused() {
  [[ "${CODE}" -eq 2 ]] || fail "expected exit 2 for a refusal, got ${CODE}: ${OUT}"
  grep -qF -- "$1" <<<"${OUT}" || fail "expected the reason [$1], got: ${OUT}"
  grep -qF "::error::" <<<"${OUT}" || fail "a refusal must be an error annotation: ${OUT}"
  [[ ! -e "${ARGS_LOG}" ]] || fail "the CLI must not run when the input is refused"
  grep -qxF "exit-code=2" "${GITHUB_OUTPUT}" || fail "a refusal must set exit-code=2"
  grep -qxF "verdict=error" "${GITHUB_OUTPUT}" || fail "a refusal must set verdict=error"
}

JUNIT_ARGS=()

# --- files, passing -----------------------------------------------------------------------------

reset_env
run
[[ "${CODE}" -eq 0 ]] || fail "passing suite: expected 0, got ${CODE}: ${OUT}"
JUNIT="${GITHUB_WORKSPACE}/apiome-contract-tests.xml"
JUNIT_ARGS=(--junit "${JUNIT}" --format md)
expect_args contract test contracts "${JUNIT_ARGS[@]}"
grep -qxF "${GITHUB_WORKSPACE}" "${CWD_LOG}" || fail "the CLI must run in the workspace: $(cat "${CWD_LOG}")"
grep -qxF "APIOME_API_KEY=secret-key" "${ENV_LOG}" || fail "API key not passed in the environment"
grep -qxF "APIOME_TENANT_ID=acme" "${ENV_LOG}" || fail "tenant not passed in the environment"
grep -qxF "APIOME_BASE_URL=https://api.apiome.dev" "${ENV_LOG}" || fail "default base URL"
grep -qxF "APIOME_LOAD_DOTENV=0" "${ENV_LOG}" || fail "dotenv loading not disabled"
if grep -q "secret-key" <<<"${OUT}"; then fail "the key must never be printed"; fi
grep -qxF "exit-code=0" "${GITHUB_OUTPUT}" || fail "exit-code output"
grep -qxF "verdict=passed" "${GITHUB_OUTPUT}" || fail "verdict output"
grep -qxF "report-path=${GITHUB_WORKSPACE}/apiome-contract-test.md" "${GITHUB_OUTPUT}" || fail "report-path output"
grep -qxF "comment-path=${GITHUB_WORKSPACE}/apiome-contract-comment.md" "${GITHUB_OUTPUT}" || fail "comment-path output"
grep -qxF "junit-path=${JUNIT}" "${GITHUB_OUTPUT}" || fail "junit-path output"
grep -q "### Contract tests: passed" "${GITHUB_STEP_SUMMARY}" || fail "job summary"
grep -qxF "marker=<!-- apiome-contract-action:contract-test -->" "${STICKY_LOG}" || fail "sticky marker: $(cat "${STICKY_LOG}")"
grep -qxF "section=" "${STICKY_LOG}" || fail "the comment is one whole body, not a section"
grep -qxF "pr=42" "${STICKY_LOG}" || fail "sticky PR number"
grep -qxF "token=gh-token" "${STICKY_LOG}" || fail "sticky token"
if grep -q "Wrote the JUnit report" "${STICKY_LOG}"; then fail "the JUnit notice is not a message for the comment"; fi
if grep -q "<details>" "${STICKY_LOG}"; then fail "no messages section for a clean pass"; fi

# --- files, failing: the job fails and the comment lists the failing case ----------------------------

reset_env
install_cli_stub 9 "${FAILED_REPORT}"
run
[[ "${CODE}" -eq 9 ]] || fail "failing contract: expected 9, got ${CODE}"
grep -qxF "verdict=failed" "${GITHUB_OUTPUT}" || fail "verdict=failed"
grep -qF -- '- `contracts/pets.contract.yaml` › #2 get one pet › response.body.schema' "${STICKY_LOG}" ||
  fail "the comment must list the failing case: $(cat "${STICKY_LOG}")"
grep -q "A case failed" "${STICKY_LOG}" || fail "the comment explains exit 9"
grep -qF -- '#2 get one pet' "${GITHUB_STEP_SUMMARY}" || fail "the summary lists the failing case"
grep -q "::error::contract-action: apiome contract test exited 9 — failed" <<<"${OUT}" || fail "failure annotation"
grep -qxF "junit-path=${GITHUB_WORKSPACE}/apiome-contract-tests.xml" "${GITHUB_OUTPUT}" ||
  fail "a failing run still hands the JUnit file to the upload"

# --- every exit code goes through ------------------------------------------------------------------

for code in 8 1 2; do
  reset_env
  install_cli_stub "${code}" "" "something went wrong"
  run
  [[ "${CODE}" -eq "${code}" ]] || fail "stub exit ${code}, step exit ${CODE}"
  grep -q "something went wrong" "${STICKY_LOG}" || fail "stderr must reach the comment (exit ${code})"
  grep -q "something went wrong" <<<"${OUT}" || fail "stderr must reach the log (exit ${code})"
done
grep -qxF "### Contract tests: could not run" "${STICKY_LOG}" || fail "a run without a report still has a heading"

# --- inputs --------------------------------------------------------------------------------------------

reset_env
export INPUT_PATH=$'contracts\napi/contracts\n' INPUT_VERSION=2.1.0-draft INPUT_PROFILE=strict \
  INPUT_FAIL_ON_UNCHECKED=true INPUT_JUNIT=out/contracts.xml INPUT_BASE_URL=http://localhost:8000
mkdir -p "${GITHUB_WORKSPACE}/out"
run
[[ "${CODE}" -eq 0 ]] || fail "options: expected 0, got ${CODE}: ${OUT}"
expect_args contract test contracts api/contracts --version 2.1.0-draft --profile strict --fail-on-unchecked \
  --junit "${GITHUB_WORKSPACE}/out/contracts.xml" --format md
grep -qxF "APIOME_BASE_URL=http://localhost:8000" "${ENV_LOG}" || fail "base-url input"
grep -qF '_Suite: `contracts` `api/contracts` · commit `0123456789ab` · version `2.1.0-draft` · profile `strict`_' \
  "${STICKY_LOG}" || fail "context line: $(cat "${STICKY_LOG}")"

# record: commit and build URL go with it.
reset_env
export INPUT_RECORD=true
run
expect_args contract test contracts --record --commit 0123456789abcdef \
  --build-url https://github.com/acme/web/actions/runs/7 "${JUNIT_ARGS[@]}"

# Saved contracts by handle, and every saved contract of a project.
reset_env
export INPUT_CONTRACTS=$'pets\ncheckout'
run
expect_args contract test --contract pets --contract checkout --commit 0123456789abcdef \
  --build-url https://github.com/acme/web/actions/runs/7 "${JUNIT_ARGS[@]}"
grep -qF '_Suite: saved contracts `pets` `checkout`' "${STICKY_LOG}" || fail "saved suite label"
reset_env
export INPUT_PROJECT=petstore INPUT_PROFILE=lenient
run
expect_args contract test --all --project petstore --profile lenient --commit 0123456789abcdef \
  --build-url https://github.com/acme/web/actions/runs/7 "${JUNIT_ARGS[@]}"

# Credentials from the environment when the inputs are empty.
reset_env
unset INPUT_API_KEY INPUT_TENANT
export APIOME_API_KEY=env-key APIOME_TENANT_ID=env-tenant APIOME_BASE_URL=https://apiome.example.com
run
[[ "${CODE}" -eq 0 ]] || fail "env credentials: expected 0, got ${CODE}: ${OUT}"
grep -qxF "APIOME_API_KEY=env-key" "${ENV_LOG}" || fail "APIOME_API_KEY fallback"
grep -qxF "APIOME_TENANT_ID=env-tenant" "${ENV_LOG}" || fail "APIOME_TENANT_ID fallback"
grep -qxF "APIOME_BASE_URL=https://apiome.example.com" "${ENV_LOG}" || fail "APIOME_BASE_URL fallback"

# --- comments --------------------------------------------------------------------------------------------

# A failing comment never changes the result.
reset_env
install_sticky_stub 1
run
[[ "${CODE}" -eq 0 ]] || fail "a failed comment must not fail the step (got ${CODE})"
grep -q "::warning::contract-action: could not update the pull-request comment" <<<"${OUT}" || fail "comment warning"

# Outside a pull request, or with comment=false, nothing is posted; the summary is still written.
reset_env
export PR_NUMBER=""
run
[[ ! -e "${STICKY_LOG}" ]] || fail "no comment outside a pull request"
grep -q "not a pull request; no comment posted" <<<"${OUT}" || fail "say why no comment"
grep -q "### Contract tests: passed" "${GITHUB_STEP_SUMMARY}" || fail "summary outside a pull request"
reset_env
export INPUT_COMMENT=false
run
[[ ! -e "${STICKY_LOG}" ]] || fail "comment=false must not post"

# comment-id keys the comment.
reset_env
export INPUT_COMMENT_ID=web-app
run
grep -qxF "marker=<!-- apiome-contract-action:contract-test:web-app -->" "${STICKY_LOG}" || fail "comment-id marker"

# --- refusals --------------------------------------------------------------------------------------------

reset_env; export INPUT_PATH=missing; run
expect_refused "contract path not found: missing — keep the contract files beside the code, such as contracts/*.contract.yaml"
reset_env; rm -rf "${GITHUB_WORKSPACE}/contracts"; run; expect_refused "contract path not found: contracts"
reset_env; export INPUT_CONTRACTS=pets INPUT_PROJECT=petstore; run
expect_refused "give 'contracts' (saved contracts by handle) or 'project' (every saved contract of a project), not both"
reset_env; export INPUT_CONTRACTS=pets INPUT_PATH=contracts; run
expect_refused "give 'path' (contract files in the repository) or 'contracts' / 'project' (saved contracts), not both"
reset_env; export INPUT_PROJECT=petstore INPUT_RECORD=true; run
expect_refused "'record' stores a run of a contract file's saved contract"
reset_env; export INPUT_PROFILE=loose; run; expect_refused "input 'profile' must be strict, balanced or lenient (got: loose)"
reset_env; export INPUT_RECORD=yes; run; expect_refused "input 'record' must be true or false (got: yes)"
reset_env; export INPUT_FAIL_ON_UNCHECKED=1; run; expect_refused "input 'fail-on-unchecked' must be true or false (got: 1)"
reset_env; export INPUT_COMMENT=no; run; expect_refused "input 'comment' must be true or false (got: no)"
reset_env; unset INPUT_API_KEY; run; expect_refused "input 'api-key' is required (or set APIOME_API_KEY)"
reset_env; unset INPUT_TENANT; run; expect_refused "input 'tenant' is required (or set APIOME_TENANT_ID)"
reset_env; export INPUT_BASE_URL=api.apiome.dev; run; expect_refused "input 'base-url' must be an http(s) URL (got: api.apiome.dev)"

echo "test_entrypoint: ok"
