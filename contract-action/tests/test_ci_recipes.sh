#!/usr/bin/env bash
# Smoke tests for the GitLab CI / Bitbucket Pipelines / Jenkins / Azure Pipelines contract-test
# recipes (SCT-5.5 / #7400).
#
# Each recipe's job is executed the way the runner executes it: its `script:` lines (and the
# recipe's `variables:` block, or the Jenkinsfile's `environment { }`) are pulled out and run in a
# throw-away workspace, against a stub `apiome` that logs its arguments, writes the JUnit file and
# exits with a chosen code. A renamed variable, a wrong flag or a lost exit code fails here
# without a GitLab, Bitbucket, Jenkins or Azure runner. The Contracts in CI guide must embed each
# recipe byte for byte.
#
# The section helpers below are pact-action's recipe test's, for the same recipe shapes.
#
# Usage: test_ci_recipes.sh [--recipe gitlab|bitbucket|jenkins|azure|all]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO_ROOT="$(cd "${ROOT}/.." && pwd)"
DOC="${REPO_ROOT}/apiome-docs/docs/ship/contracts/contracts-ci.mdx"

# shellcheck source=diff-action/tests/recipe_lib.sh
. "${REPO_ROOT}/diff-action/tests/recipe_lib.sh"

SELECTED="all"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --recipe)
      SELECTED="${2:?--recipe needs a value}"
      shift 2
      ;;
    *)
      echo "unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT
BIN="${TMP}/bin"
mkdir -p "${BIN}"
export PATH="${BIN}:${PATH}"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# Print the lines of one job (GitLab, Azure) or step (Bitbucket) or stage (Jenkins) of a recipe.
#
# The section starts at the first line matching the pattern and ends before the next non-blank
# line indented no deeper than it.
#
# Args: $1 — recipe file, $2 — awk regex for the section's first line.
# Stdout: the section, header included.
recipe_section() {
  awk -v header="$2" '
    !insec && $0 ~ header { insec = 1; ind = match($0, /[^ ]/); print; next }
    insec {
      if ($0 ~ /^[[:space:]]*$/) { print; next }
      if (match($0, /[^ ]/) <= ind) { exit }
      print
    }
  ' "$1"
}

# Materialise one job of a YAML recipe as a runnable script: the recipe's `variables:` followed
# by the job's script lines, under `set -e`.
#
# Args: $1 — recipe file, $2 — section header regex, $3 — destination script.
job_to_shell() {
  local section="${TMP}/section.yml"
  recipe_section "$1" "$2" >"${section}"
  {
    echo "#!/usr/bin/env bash"
    echo "set -e"
    recipe_variable_exports "$1"
    recipe_script_lines "${section}"
  } >"$3"
  chmod +x "$3"
  [[ "$(recipe_script_lines "${section}" | wc -l)" -ge 3 ]] ||
    fail "the job matching [$2] in $1 did not parse into script lines"
}

# Materialise one Jenkins stage as a runnable script: the single-quoted `environment { }` values
# (the key and the tenant placeholder come from the test, so they are skipped) followed by the
# stage's `sh '...'` lines, under `set -e` as Jenkins runs `sh` with `-e`.
#
# Args: $1 — Jenkinsfile, $2 — section header regex, $3 — destination script.
jenkins_stage_to_shell() {
  local section="${TMP}/section.groovy"
  recipe_section "$1" "$2" >"${section}"
  {
    echo "#!/usr/bin/env bash"
    echo "set -e"
    sed -nE "s/^[[:space:]]+([A-Z_]+) = '([^']*)'\$/\1 \2/p" "$1" | while read -r key value; do
      [[ "${key}" == APIOME_API_KEY || "${key}" == APIOME_TENANT_ID ]] || printf 'export %s=%q\n' "${key}" "${value}"
    done
    sed -nE "s/^[[:space:]]*sh '(.*)'\$/\1/p" "${section}"
  } >"$3"
  chmod +x "$3"
  [[ "$(sed -nE "s/^[[:space:]]*sh '(.*)'\$/\1/p" "${section}" | wc -l)" -ge 2 ]] ||
    fail "the stage matching [$2] in $1 did not parse into sh lines"
}

# Materialise one Azure Pipelines job as a runnable script: the top-level `variables:` followed
# by the body of every `- script: |` block of the job.
#
# Args: $1 — azure-pipelines.yml, $2 — section header regex, $3 — destination script.
azure_job_to_shell() {
  local section="${TMP}/section.yml"
  recipe_section "$1" "$2" >"${section}"
  {
    echo "#!/usr/bin/env bash"
    recipe_variable_exports "$1"
    awk '
      inblk && (/^[[:space:]]*$/ || match($0, /[^ ]/) > ind + 2) { print substr($0, ind + 4); next }
      { inblk = 0 }
      /^[[:space:]]*- script: \|[[:space:]]*$/ { inblk = 1; ind = match($0, /[^ ]/) }
    ' "${section}"
  } >"$3"
  chmod +x "$3"
  [[ "$(wc -l <"$3")" -ge 5 ]] || fail "the job matching [$2] in $1 did not parse into script lines"
}

# Install a stub `apiome`: logs its arguments (one per line) and the APIOME_* env, writes the
# JUnit file --junit names, prints a report, exits with the given code.
#
# Args: $1 — exit code.
install_stub() {
  cat >"${BIN}/apiome" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$@" >"\${ARGS_LOG}"
env | grep -E '^APIOME_(API_KEY|TENANT_ID|BASE_URL|LOAD_DOTENV)=' | sort >"\${ENV_LOG}"
while [[ \$# -gt 0 ]]; do
  if [[ "\$1" == "--junit" ]]; then printf '<testsuites/>\n' >"\$2"; fi
  shift
done
echo "### Contract tests: stub report (exit $1)"
exit $1
EOF
  chmod +x "${BIN}/apiome"
}

OUT=""
CODE=0
WS=""
# Run a job script in a fresh workspace (with a contracts/ folder) and the credentials.
#
# Args: $1 — script, $2 — API key, $3 — tenant; then KEY=VALUE pairs for the CI environment.
run_job() {
  local script="$1" key="$2" tenant="$3"
  shift 3
  WS="$(mktemp -d "${TMP}/ws.XXXXXX")"
  mkdir -p "${WS}/contracts"
  export ARGS_LOG="${WS}/args.log" ENV_LOG="${WS}/env.log"
  set +e
  OUT="$(cd "${WS}" && env -u APIOME_API_KEY -u APIOME_TENANT_ID -u APIOME_BASE_URL "$@" \
    ${key:+APIOME_API_KEY="${key}"} ${tenant:+APIOME_TENANT_ID="${tenant}"} "${script}" 2>&1)"
  CODE=$?
  set -e
}

# Run every case for one job: a pass and a failing contract keep their exit codes, the report and
# the JUnit file are written either way, and a missing key or tenant stops the job before the CLI.
#
# Args: $1 — label, $2 — script, $3 — the JUnit path the job writes; then the CI environment pairs.
check_job() {
  local label="$1" script="$2" junit="$3"
  shift 3
  local code expected
  expected="$(printf '%s\n' contract test contracts --junit "${junit}" --format md)"
  for code in 0 9; do
    install_stub "${code}"
    run_job "${script}" ci-key acme "$@"
    [[ "${CODE}" -eq "${code}" ]] || fail "${label}: stub exit ${code}, job exit ${CODE}: ${OUT}"
    [[ "$(cat "${ARGS_LOG}")" == "${expected}" ]] ||
      fail "${label}: CLI arguments\n--- expected\n${expected}\n--- got\n$(cat "${ARGS_LOG}")"
    grep -qxF "APIOME_API_KEY=ci-key" "${ENV_LOG}" || fail "${label}: API key not passed"
    grep -qxF "APIOME_TENANT_ID=acme" "${ENV_LOG}" || fail "${label}: tenant not passed"
    grep -qxF "APIOME_BASE_URL=https://api.apiome.dev" "${ENV_LOG}" || fail "${label}: base URL not set"
    grep -qxF "APIOME_LOAD_DOTENV=0" "${ENV_LOG}" || fail "${label}: dotenv loading not disabled"
    grep -q "stub report (exit ${code})" <<<"${OUT}" || fail "${label}: report not in the job log"
    grep -q "stub report (exit ${code})" "${WS}/contract-tests.md" || fail "${label}: contract-tests.md not written"
    [[ -f "${WS}/${junit}" ]] || fail "${label}: ${junit} not written"
  done
  install_stub 0
  run_job "${script}" "" acme "$@"
  [[ "${CODE}" -eq 2 ]] || fail "${label}: a missing key must exit 2, got ${CODE}"
  grep -q "APIOME_API_KEY is not set" <<<"${OUT}" || fail "${label}: missing key reason: ${OUT}"
  [[ ! -e "${ARGS_LOG}" ]] || fail "${label}: the CLI must not run without a key"
  run_job "${script}" ci-key "" "$@"
  [[ "${CODE}" -eq 2 ]] || fail "${label}: a missing tenant must exit 2, got ${CODE}"
  grep -q "APIOME_TENANT_ID is not set" <<<"${OUT}" || fail "${label}: missing tenant reason: ${OUT}"
  [[ ! -e "${ARGS_LOG}" ]] || fail "${label}: the CLI must not run without a tenant"
  echo "OK  ${label}"
}

# Assert the guide embeds the recipe byte for byte after its marker.
#
# Args: $1 — recipe file, $2 — marker line.
assert_doc_matches_recipe() {
  [[ -f "${DOC}" ]] || fail "guide not found: ${DOC}"
  local extracted="${TMP}/doc-block.yml"
  doc_fenced_block "${DOC}" "$2" >"${extracted}"
  [[ -s "${extracted}" ]] || fail "no fenced block after marker $2 in ${DOC}"
  diff -u "${extracted}" "$1" || fail "the guide block after $2 has drifted from $1"
}

run_gitlab() {
  local recipe="${ROOT}/recipes/.gitlab-ci.yml"
  echo "==> recipe: gitlab"
  [[ -f "${recipe}" ]] || fail "recipe not found: ${recipe}"
  grep -q 'entrypoint: \[""\]' "${recipe}" || fail "gitlab: the image entrypoint must be cleared for a shell"
  grep -q "ghcr.io/apiome/diff-action" "${recipe}" || fail "gitlab: the job must run the Apiome CLI image"
  recipe_section "${recipe}" '^contract-test:' | grep -q 'junit: contract-tests.xml' ||
    fail "gitlab: the job must report the JUnit file"
  recipe_section "${recipe}" '^contract-test:' | grep -q 'when: always' ||
    fail "gitlab: the report must be kept when the job fails"

  job_to_shell "${recipe}" '^contract-test:' "${TMP}/gl.sh"
  check_job "gitlab contract-test" "${TMP}/gl.sh" contract-tests.xml CI_COMMIT_SHA=0123456789abcdef

  assert_doc_matches_recipe "${recipe}" "{/* recipe:contract-gitlab */}"
  echo "OK  recipe: gitlab"
}

run_bitbucket() {
  local recipe="${ROOT}/recipes/bitbucket-pipelines.yml"
  echo "==> recipe: bitbucket"
  [[ -f "${recipe}" ]] || fail "recipe not found: ${recipe}"
  grep -q "ghcr.io/apiome/diff-action" "${recipe}" || fail "bitbucket: the step must run the Apiome CLI image"
  recipe_section "${recipe}" '^  pull-requests:' | grep -q "step: \*contract-test" ||
    fail "bitbucket: the step must run on pull requests"

  job_to_shell "${recipe}" '- step: &contract-test$' "${TMP}/bb.sh"
  # Bitbucket picks test reports up from test-results/.
  check_job "bitbucket Contract tests" "${TMP}/bb.sh" test-results/contract-tests.xml BITBUCKET_COMMIT=0123456789abcdef

  assert_doc_matches_recipe "${recipe}" "{/* recipe:contract-bitbucket */}"
  echo "OK  recipe: bitbucket"
}

run_jenkins() {
  local recipe="${ROOT}/recipes/Jenkinsfile"
  echo "==> recipe: jenkins"
  [[ -f "${recipe}" ]] || fail "recipe not found: ${recipe}"
  grep -q "credentials('apiome-contracts-key')" "${recipe}" || fail "jenkins: the key must come from a Jenkins credential"
  grep -q "image 'ghcr.io/apiome/diff-action" "${recipe}" || fail "jenkins: the stage must run in the Apiome CLI image"
  if grep -qE '^[[:space:]]*sh +"' "${recipe}"; then
    fail "jenkins: commands must be single-quoted so Groovy never interpolates the key"
  fi
  recipe_section "${recipe}" "stage[(]'Contract tests'[)]" | grep -q "junit testResults: 'contract-tests.xml'" ||
    fail "jenkins: the stage must publish the JUnit file"

  jenkins_stage_to_shell "${recipe}" "stage[(]'Contract tests'[)]" "${TMP}/jk.sh"
  check_job "jenkins Contract tests" "${TMP}/jk.sh" contract-tests.xml GIT_COMMIT=0123456789abcdef

  assert_doc_matches_recipe "${recipe}" "{/* recipe:contract-jenkins */}"
  echo "OK  recipe: jenkins"
}

run_azure() {
  local recipe="${ROOT}/recipes/azure-pipelines.yml"
  echo "==> recipe: azure"
  [[ -f "${recipe}" ]] || fail "recipe not found: ${recipe}"
  grep -q "^pr:" "${recipe}" || fail "azure: the pipeline must be wired to pull requests"
  grep -q "container: ghcr.io/apiome/diff-action" "${recipe}" || fail "azure: the job must run in the Apiome CLI image"
  grep -q 'APIOME_API_KEY: \$(APIOME_API_KEY)' "${recipe}" || fail "azure: the step must map the secret key"
  recipe_section "${recipe}" '^      - task: PublishTestResults@2' | grep -q "condition: always()" ||
    fail "azure: the JUnit file must be published when the job fails"

  azure_job_to_shell "${recipe}" '^  - job: ContractTests$' "${TMP}/az.sh"
  check_job "azure Contract tests" "${TMP}/az.sh" contract-tests.xml BUILD_SOURCEVERSION=0123456789abcdef

  # Azure leaves an unset secret as the literal macro text; the job must treat that as missing.
  install_stub 0
  run_job "${TMP}/az.sh" '$(APIOME_API_KEY)' acme BUILD_SOURCEVERSION=0123456789abcdef
  [[ "${CODE}" -eq 2 ]] || fail "azure: an unexpanded secret macro must exit 2, got ${CODE}"
  grep -q "APIOME_API_KEY is not set" <<<"${OUT}" || fail "azure: unexpanded macro reason: ${OUT}"

  assert_doc_matches_recipe "${recipe}" "{/* recipe:contract-azure */}"
  echo "OK  recipe: azure"
}

case "${SELECTED}" in
  gitlab) run_gitlab ;;
  bitbucket) run_bitbucket ;;
  jenkins) run_jenkins ;;
  azure) run_azure ;;
  all)
    run_gitlab
    run_bitbucket
    run_jenkins
    run_azure
    ;;
  *)
    echo "unknown recipe: ${SELECTED} (expected gitlab, bitbucket, jenkins, azure, or all)" >&2
    exit 2
    ;;
esac

echo "test_ci_recipes: ok (${SELECTED})"
