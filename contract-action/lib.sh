#!/usr/bin/env bash
# Pure helpers for apiome/contract-action (SCT-5.5 / #7400). Sourced by entrypoint.sh and the
# tests; nothing here reaches the network. Written for bash 3.2 (macOS) as well as the runners'
# bash 5.
#
# The generic input helpers — set_output, bool_input and input_lines — are pact-action's: a
# repository action is downloaded whole, so the sibling folder is always next to this one.

CONTRACT_ACTION_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=pact-action/lib.sh
. "${CONTRACT_ACTION_DIR}/../pact-action/lib.sh"

# The strictness profiles `apiome contract test --profile` accepts.
CONTRACT_PROFILES="strict balanced lenient"

# Check a profile input.
#
# Args: $1 — the raw value (empty means each contract's own profile).
# Stdout: the refusal reason when the value is not a profile.
# Returns: 0 for empty or a known profile, 1 otherwise.
profile_input() {
  local profile
  [[ -n "$1" ]] || return 0
  for profile in ${CONTRACT_PROFILES}; do
    [[ "$1" != "${profile}" ]] || return 0
  done
  echo "input 'profile' must be strict, balanced or lenient (got: $1)"
  return 1
}

# What an `apiome contract test` exit code means, in a few words.
#
# Args: $1 — the exit code.
# Stdout: `passed`, `failed`, `unchecked` or `error` — the action's `verdict` output.
verdict_for_code() {
  case "$1" in
    0) echo passed ;;
    9) echo failed ;;
    8) echo unchecked ;;
    *) echo error ;;
  esac
}

# A sentence explaining an exit code, for the summary and the comment.
#
# Args: $1 — the exit code.
# Stdout: one line of Markdown.
explain_code() {
  case "$1" in
    0) echo "Every contract passed." ;;
    9) echo "**A case failed** (exit 9): the **Failures** list names the file, the case and the finding." ;;
    8) echo "**A case could not be checked** (exit 8, \`fail-on-unchecked\`): see why under the case." ;;
    1) echo "**A contract could not run** (exit 1): Apiome was unreachable or busy, or a run did not finish in time. Run the job again." ;;
    2) echo "**A usage problem** (exit 2): a contract file that cannot be read, an unknown version, or a rejected API key. The messages below name it." ;;
    *) echo "**The check stopped** (exit $1)." ;;
  esac
}

# The key that names one sticky comment, safe inside an HTML comment.
#
# Args: $1 — the comment-id input.
# Stdout: `contract-test`, or `contract-test:<id>` when one pull request runs several suites.
comment_key() {
  local key="contract-test"
  [[ -z "$1" ]] || key="${key}:$1"
  # Anything but a plain name character becomes '-', squeezed, so `-->` can never close the marker.
  printf '%s' "${key}" | tr -c 'A-Za-z0-9._@:/+' '-' | tr -s '-'
  echo
}

# Render the job-summary / PR-comment body for one run.
#
# The CLI's Markdown (`--format md`) already carries the verdict heading, the table of contracts
# and the **Failures** list; this adds what was asked for (commit, version, profile), the meaning
# of a non-zero exit, and any messages the CLI printed.
#
# Args: $1 — exit code, $2 — report file (the CLI's Markdown stdout), $3 — stderr file,
#   $4 — commit, $5 — version input, $6 — profile input, $7 — what ran (e.g. `contracts`, or
#   `saved contracts of petstore`).
# Stdout: markdown.
render_comment() {
  local code="$1" report="$2" errors="$3" commit="$4" version="$5" profile="$6" suite="$7"
  local short="${commit:0:12}"

  if [[ -s "${report}" ]]; then
    cat "${report}"
  else
    echo "### Contract tests: could not run"
  fi
  echo
  local context="Suite: ${suite}"
  [[ -z "${short}" ]] || context="${context} · commit \`${short}\`"
  [[ -z "${version}" ]] || context="${context} · version \`${version}\`"
  [[ -z "${profile}" ]] || context="${context} · profile \`${profile}\`"
  echo "_${context}_"
  if [[ "${code}" -ne 0 ]]; then
    echo
    explain_code "${code}"
  fi
  if [[ -s "${errors}" ]]; then
    echo
    echo "<details><summary>Messages</summary>"
    echo
    echo '```text'
    cat "${errors}"
    echo '```'
    echo
    echo "</details>"
  fi
}
