#!/usr/bin/env bash
# The fixture stack the contract-action workflow runs the action against (SCT-5.5 / #7400).
#
#   stack.sh up    Postgres → migrate → seed → MinIO → REST (role `api`) → apiome-worker and
#                  apiome-scheduler (imports run as jobs in the worker; `rest` alone would leave
#                  the import `queued (0%)` until it timed out), then imports openapi.yaml as the project
#                  `contract-action-fixture`, version 1.0.0 (a draft), with the dev seed's key.
#                  Writes APIOME_BASE_URL, FIXTURE_TENANT and FIXTURE_API_KEY to GITHUB_ENV.
#   stack.sh down  Saves the stack's logs to $STACK_LOG_DIR (when set) and removes the stack.
#
# Env:
#   COMPOSE_PROJECT_NAME   required — one compose project per run, so a dev stack (or another
#                          run) on the same machine is untouched
#   APIOME_REST_HTTP_PORT, POSTGRES_PUBLISH_PORT, MINIO_API_PUBLISH_PORT, MINIO_CONSOLE_PUBLISH_PORT
#                          host ports (compose defaults 8000 / 5432 / 9000 / 9001)
#   STACK_LOG_DIR          where `down` writes compose.log
#   GITHUB_ENV             set by the runner
# Needs: docker (with compose) and the `apiome` CLI on PATH.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${HERE}/../../.." && pwd)"
: "${COMPOSE_PROJECT_NAME:?set COMPOSE_PROJECT_NAME so the fixture stack never touches another stack}"
cd "${REPO_ROOT}"

# The dev seed's tenant and API key (apiome-db/seed/dev): a throw-away stack, never production.
TENANT=acme-corp
API_KEY=sk_devseed00000000000000000000000000000000000000000000000000000000
PROJECT=contract-action-fixture

case "${1:-}" in
  up)
    echo "==> Fixture stack ${COMPOSE_PROJECT_NAME}: postgres, migrate, seed, minio, rest, worker, scheduler"
    docker compose up --build --wait rest apiome-worker apiome-scheduler
    base_url="http://127.0.0.1:${APIOME_REST_HTTP_PORT:-8000}"

    echo "==> Import tests/stack/openapi.yaml as ${PROJECT} 1.0.0"
    APIOME_BASE_URL="${base_url}" APIOME_TENANT_ID="${TENANT}" APIOME_API_KEY="${API_KEY}" APIOME_LOAD_DOTENV=0 \
      apiome import openapi "${HERE}/openapi.yaml" --project-slug "${PROJECT}" --version 1.0.0

    if [[ -n "${GITHUB_ENV:-}" ]]; then
      {
        echo "APIOME_BASE_URL=${base_url}"
        echo "FIXTURE_TENANT=${TENANT}"
        echo "FIXTURE_API_KEY=${API_KEY}"
      } >>"${GITHUB_ENV}"
    fi
    echo "==> Fixture stack ready at ${base_url}"
    ;;
  down)
    if [[ -n "${STACK_LOG_DIR:-}" ]]; then
      mkdir -p "${STACK_LOG_DIR}"
      docker compose logs --no-color >"${STACK_LOG_DIR}/compose.log" 2>&1 || true
    fi
    docker compose down -v || true
    ;;
  *)
    echo "usage: stack.sh up|down" >&2
    exit 2
    ;;
esac
