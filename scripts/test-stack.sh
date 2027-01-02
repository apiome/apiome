#!/usr/bin/env bash
#
# One command starts a seeded Apiome test stack, so a change can be tried unattended (REL-6, #8088).
#
#   scripts/test-stack.sh up [--with browse,mock,mcp,metrics,worker,probe]   start it; prints the URLs, sign-in and API key
#   scripts/test-stack.sh status                        say what runs (exit 0 when everything answers)
#   scripts/test-stack.sh down                          stop it and remove its data
#
# `up` starts PostgreSQL, migrates, loads the development seed, then starts apiome-rest and
# apiome-ui on this machine, waits until each one answers, and checks that the seeded sign-in and
# API key work. Browse, the mock, the MCP server, the metrics database and a worker of its own are
# options (`--with`), off by default.
#
# The metrics database (`--with metrics`, OPS-1.6 #8177): the VictoriaMetrics production runs, with
# 35 days of history written by scripts/test-stack/seed_metrics.py, so the monitor API has data to
# answer from. The history holds a recorded incident (its deploy, alert, change and written lines come with the
# database's seed), and the two published Orders API versions are scored, so every panel of the monitor site
# has something to show (OPS-1.11, #8182). It runs `victoria-metrics-prod` from VICTORIA_METRICS_BIN or the PATH; without one,
# a Docker container on the host's network. It collects the stack's REST API every 15 seconds, and its
# PostgreSQL through scripts/test-stack/postgres_exporter.py, which stands in for production's collector.
#
# Backups (OPS-1.10 #8181): REST reads .test-stack/<name>/backups, where scripts/test-stack/seed_backups.py
# writes 30 nights of backup manifests (one night missing) and one practised restore. Delete a night's
# `*.manifest.json` there and the Operations page marks that night as missed.
#
# A worker of its own (`--with worker`, OPS-1.9 #8180): jobs leave the REST process for a worker and a
# scheduler, as in production, so either can be stopped by itself:
#   kill "$(cat .test-stack/default/worker.pid)"
# With `metrics` too, the metrics database collects both.
#
# With `metrics`, the UI, Browse, the mock and the MCP server publish their numbers on ports of their own and the
# metrics database collects each one that runs (OPS-1.12, #8185).
#
# The outside probe (`--with metrics,probe`, OPS-1.14 #8187): production answers the internet through one
# proxy, and a probe on another machine asks each public address once a minute. Here
# scripts/test-stack/front_proxy.py stands in for that proxy, with one port for each service that runs
# (from APIOME_TEST_STACK_PROBE_PORT: app, browse, api, mcp, mock), and deploy/probe/outside_probe.py asks
# them and reports straight to REST. Stop the proxy and every address is failed within two minutes:
#   kill "$(cat .test-stack/default/proxy.pid)"
# Stop the probe instead and they have no reading:
#   kill "$(cat .test-stack/default/probe.pid)"
#
# The database:
#   * APIOME_TEST_STACK_PG_URL set: a scratch database on that PostgreSQL (16, with pgvector). The
#     stack creates it, marks it, and drops it on `down`; it never touches a database it did not
#     create.
#   * otherwise, with Docker: one pgvector/pgvector:pg16-bookworm container, removed on `down`.
#   * neither: it stops at once and says what to install.
#
# Two at once (from two clones): give the second a name and other ports,
#   APIOME_TEST_STACK_NAME=b APIOME_TEST_STACK_PORT_OFFSET=100 scripts/test-stack.sh up
#
# Settings (environment):
#   APIOME_TEST_STACK_NAME         stack name (default `default`): names the state, container and database
#   APIOME_TEST_STACK_PG_URL       PostgreSQL to use instead of Docker, e.g. postgresql://postgres@localhost:5432/postgres
#   APIOME_TEST_STACK_DB_NAME      scratch database (default apiome_test_stack_<name>)
#   APIOME_TEST_STACK_PORT_OFFSET  added to every default port (default 0)
#   APIOME_TEST_STACK_UI_PORT      default 3000     APIOME_TEST_STACK_REST_PORT  default 8000
#   APIOME_TEST_STACK_BROWSE_PORT  default 3001     APIOME_TEST_STACK_MOCK_PORT  default 8775
#   APIOME_TEST_STACK_MCP_PORT     default 8765     APIOME_TEST_STACK_DB_PORT    default 55432 (Docker only)
#   APIOME_TEST_STACK_METRICS_PORT default 8428     APIOME_TEST_STACK_METRICS_DAYS  days of seeded history (default 35)
#   APIOME_TEST_STACK_PG_METRICS_PORT default 9187  PostgreSQL's numbers, for the metrics database
#   APIOME_TEST_STACK_WORKER_PORT  default 8001     APIOME_TEST_STACK_SCHEDULER_PORT  default 8002 (health and metrics)
#   APIOME_TEST_STACK_{UI,BROWSE,MCP,MOCK}_METRICS_PORT  default 9464 to 9467 (with metrics only)
#   APIOME_TEST_STACK_PROBE_PORT   default 3900: the stand-in proxy's first port of five (with probe only)
#   VICTORIA_METRICS_BIN           the metrics database's binary, instead of one on the PATH or Docker
#   APIOME_TEST_STACK_TIMEOUT      seconds to wait for each service (default 300)
#   UV_PYTHON                      Python for the uv services (default 3.12, as in their Docker images)
#
# Development only: it refuses NODE_ENV=production, listens on 127.0.0.1 only, and signs in with the
# seed's documented development account. State and logs: .test-stack/<name>/ (ignored by git).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_HELPER="$ROOT/scripts/test-stack/db.mjs"

# ─── The seed's documented development fixtures (apiome-db/seed/dev) ─────────────────────────────
SEED_EMAIL="ada@example.com"
# The development password and raw API key are written once, in comments of the seed files that
# store their hashes; read them there.
SEED_PASSWORD="$(sed -n 's/^-- Password:[[:space:]]*\([^[:space:]]*\).*/\1/p' "$ROOT/apiome-db/seed/dev/001_user.sql")"
SEED_API_KEY="$(sed -n 's/^--[[:space:]]*\(sk_devseed[0-9a-z]*\)[[:space:]]*$/\1/p' "$ROOT/apiome-db/seed/dev/005_api_key.sql")"
SEED_TENANT_ID="00000000-0000-4000-8000-000000000002"
SEED_TENANT_SLUG="acme-corp"
# The admin console (/admin) and the monitor site (/monitor, OPS-1.26 #8383) each have a password of
# their own. The stack gives both services the same development values; they must differ.
DEV_ADMIN_PASSWORD="apiome-admin-dev"
DEV_MONITOR_PASSWORD="apiome-monitor-dev"
# The outside probe's token (OPS-1.14, #8187), for REST and the probe of this stack.
DEV_PROBE_TOKEN="apiome-probe-dev-token-for-the-test-stack"

DOCKER_IMAGE="pgvector/pgvector:pg16-bookworm"
# The version `victoriametrics` in docker-compose.prod.yml runs.
METRICS_DOCKER_IMAGE="victoriametrics/victoria-metrics:v1.159.0"
PG_METRICS_SERVER="$ROOT/scripts/test-stack/postgres_exporter.py"
METRICS_SEEDER="$ROOT/scripts/test-stack/seed_metrics.py"
BACKUPS_SEEDER="$ROOT/scripts/test-stack/seed_backups.py"
FRONT_PROXY="$ROOT/scripts/test-stack/front_proxy.py"
OUTSIDE_PROBE="$ROOT/deploy/probe/outside_probe.py"
OPTIONAL_SERVICES="browse mock mcp metrics worker probe"

# The Python services run on the interpreter their Docker images use. Left to itself, uv may pick a
# newer one that their binary dependencies (psycopg2-binary, rpds-py) have no wheels for yet.
export UV_PYTHON="${UV_PYTHON:-3.12}"
# Every `uv run` here is `--frozen`: it installs what the lockfiles say and never rewrites them, so
# starting the stack leaves the checkout under test unchanged.

log() { printf '%s\n' "$*"; }
warn() { printf 'test-stack: %s\n' "$*" >&2; }
die() {
  printf 'test-stack: %s\n' "$*" >&2
  exit 1
}

usage() {
  sed -n '3,7p' "$0" | sed 's/^# \{0,1\}//'
  log ""
  log "See the header of scripts/test-stack.sh, or AGENTS.md › Testing a change."
}

# ─── Settings ────────────────────────────────────────────────────────────────────────────────────

# Read an integer setting; die with the variable's name when it is not one.
#   $1 variable name   $2 default
int_setting() {
  local value="${!1:-$2}"
  [[ "$value" =~ ^[0-9]+$ ]] || die "$1 must be a whole number, got \"$value\"."
  printf '%s' "$value"
}

load_settings() {
  STACK_NAME="${APIOME_TEST_STACK_NAME:-default}"
  [[ "$STACK_NAME" =~ ^[a-z0-9][a-z0-9_-]{0,29}$ ]] ||
    die "APIOME_TEST_STACK_NAME must be lower-case letters, digits, - or _ (30 at most), got \"$STACK_NAME\"."

  local offset
  offset="$(int_setting APIOME_TEST_STACK_PORT_OFFSET 0)"
  UI_PORT="$(int_setting APIOME_TEST_STACK_UI_PORT $((3000 + offset)))"
  BROWSE_PORT="$(int_setting APIOME_TEST_STACK_BROWSE_PORT $((3001 + offset)))"
  REST_PORT="$(int_setting APIOME_TEST_STACK_REST_PORT $((8000 + offset)))"
  MCP_PORT="$(int_setting APIOME_TEST_STACK_MCP_PORT $((8765 + offset)))"
  MOCK_PORT="$(int_setting APIOME_TEST_STACK_MOCK_PORT $((8775 + offset)))"
  DB_PORT="$(int_setting APIOME_TEST_STACK_DB_PORT $((55432 + offset)))"
  METRICS_PORT="$(int_setting APIOME_TEST_STACK_METRICS_PORT $((8428 + offset)))"
  PG_METRICS_PORT="$(int_setting APIOME_TEST_STACK_PG_METRICS_PORT $((9187 + offset)))"
  WORKER_PORT="$(int_setting APIOME_TEST_STACK_WORKER_PORT $((8001 + offset)))"
  SCHEDULER_PORT="$(int_setting APIOME_TEST_STACK_SCHEDULER_PORT $((8002 + offset)))"
  UI_METRICS_PORT="$(int_setting APIOME_TEST_STACK_UI_METRICS_PORT $((9464 + offset)))"
  BROWSE_METRICS_PORT="$(int_setting APIOME_TEST_STACK_BROWSE_METRICS_PORT $((9465 + offset)))"
  MCP_METRICS_PORT="$(int_setting APIOME_TEST_STACK_MCP_METRICS_PORT $((9466 + offset)))"
  MOCK_METRICS_PORT="$(int_setting APIOME_TEST_STACK_MOCK_METRICS_PORT $((9467 + offset)))"
  PROBE_PORT="$(int_setting APIOME_TEST_STACK_PROBE_PORT $((3900 + offset)))"
  METRICS_DAYS="$(int_setting APIOME_TEST_STACK_METRICS_DAYS 35)"
  ((METRICS_DAYS >= 1 && METRICS_DAYS <= 60)) || die "APIOME_TEST_STACK_METRICS_DAYS must be from 1 to 60, got \"$METRICS_DAYS\"."
  TIMEOUT="$(int_setting APIOME_TEST_STACK_TIMEOUT 300)"

  DB_NAME="${APIOME_TEST_STACK_DB_NAME:-apiome_test_stack_${STACK_NAME//-/_}}"
  [[ "$DB_NAME" =~ ^[a-z_][a-z0-9_]{0,62}$ ]] ||
    die "APIOME_TEST_STACK_DB_NAME must be lower-case letters, digits and _ (63 at most), got \"$DB_NAME\"."

  PG_URL="${APIOME_TEST_STACK_PG_URL:-}"
  STATE_DIR="$ROOT/.test-stack/$STACK_NAME"
  STATE_FILE="$STATE_DIR/stack.env"
  MARKER="apiome-test-stack:$STACK_NAME"
  CONTAINER="apiome-test-stack-$STACK_NAME-db"
  METRICS_CONTAINER="apiome-test-stack-$STACK_NAME-metrics"
  METRICS_BACKEND=""
}

# Development only: the stack loads fixtures with a published password and API key.
refuse_production() {
  if [[ "${NODE_ENV:-}" == "production" ]]; then
    die "NODE_ENV=production: the test stack is for development only (it loads the seed's public sign-in and API key). Unset NODE_ENV and run it again."
  fi
}

# Is Docker usable (the CLI is there and the daemon answers)?
docker_ready() {
  command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1
}

# Pick the database: a PostgreSQL named by APIOME_TEST_STACK_PG_URL, else Docker, else stop.
choose_backend() {
  if [[ -n "$PG_URL" ]]; then
    BACKEND="postgres"
  elif docker_ready; then
    BACKEND="docker"
  elif command -v docker >/dev/null 2>&1; then
    die "Docker is installed but not running. Start Docker, or set APIOME_TEST_STACK_PG_URL to a PostgreSQL 16 server with pgvector (e.g. postgresql://postgres@localhost:5432/postgres)."
  else
    die "Needs Docker or PostgreSQL, and found neither. Install Docker (https://docs.docker.com/get-docker/), or install PostgreSQL 16 with pgvector and set APIOME_TEST_STACK_PG_URL (e.g. postgresql://postgres@localhost:5432/postgres)."
  fi
}

# Pick how the metrics database runs: its binary when there is one, else Docker, else stop.
choose_metrics_backend() {
  if [[ -n "${VICTORIA_METRICS_BIN:-}" ]]; then
    [[ -x "$VICTORIA_METRICS_BIN" ]] || die "VICTORIA_METRICS_BIN is \"$VICTORIA_METRICS_BIN\", which is not a program that can be run."
    METRICS_BACKEND="binary"
  elif command -v victoria-metrics-prod >/dev/null 2>&1; then
    VICTORIA_METRICS_BIN="$(command -v victoria-metrics-prod)"
    METRICS_BACKEND="binary"
  elif docker_ready; then
    METRICS_BACKEND="docker"
  else
    die "--with metrics needs VictoriaMetrics, and found neither its binary nor a running Docker. Start Docker, or download victoria-metrics-prod (https://github.com/VictoriaMetrics/VictoriaMetrics/releases/tag/v1.159.0) and set VICTORIA_METRICS_BIN to it."
  fi
}

# ─── State (.test-stack/<name>/stack.env: KEY=VALUE lines, read without `source`) ─────────────────

save_state() {
  mkdir -p "$STATE_DIR"
  {
    printf 'BACKEND=%s\n' "$BACKEND"
    printf 'DB_NAME=%s\n' "$DB_NAME"
    printf 'PG_URL=%s\n' "$PG_URL"
    printf 'DATABASE_URL=%s\n' "$DATABASE_URL"
    printf 'UI_PORT=%s\nBROWSE_PORT=%s\nREST_PORT=%s\nMCP_PORT=%s\nMOCK_PORT=%s\nDB_PORT=%s\n' \
      "$UI_PORT" "$BROWSE_PORT" "$REST_PORT" "$MCP_PORT" "$MOCK_PORT" "$DB_PORT"
    printf 'WITH=%s\n' "$WITH"
    printf 'METRICS_PORT=%s\nPG_METRICS_PORT=%s\nMETRICS_BACKEND=%s\n' "$METRICS_PORT" "$PG_METRICS_PORT" "$METRICS_BACKEND"
    printf 'WORKER_PORT=%s\nSCHEDULER_PORT=%s\n' "$WORKER_PORT" "$SCHEDULER_PORT"
    printf 'PROBE_PORT=%s\n' "$PROBE_PORT"
    printf 'AUTH_SECRET=%s\nMOCK_TOKEN=%s\nMCP_SECRET=%s\n' "$AUTH_SECRET" "$MOCK_TOKEN" "$MCP_SECRET"
  } >"$STATE_FILE"
  chmod 600 "$STATE_FILE"
}

# Load the state of an earlier `up`; returns 1 when there is none.
load_state() {
  [[ -f "$STATE_FILE" ]] || return 1
  local key value
  while IFS='=' read -r key value; do
    case "$key" in
      BACKEND | DB_NAME | PG_URL | DATABASE_URL | UI_PORT | BROWSE_PORT | REST_PORT | MCP_PORT | MOCK_PORT | DB_PORT | WITH | METRICS_PORT | PG_METRICS_PORT | METRICS_BACKEND | WORKER_PORT | SCHEDULER_PORT | PROBE_PORT | AUTH_SECRET | MOCK_TOKEN | MCP_SECRET)
        printf -v "$key" '%s' "$value"
        ;;
    esac
  done <"$STATE_FILE"
}

# ─── Processes ───────────────────────────────────────────────────────────────────────────────────

# The pid an earlier start recorded for a service, when that process still runs.
#   $1 service
running_pid() {
  local file="$STATE_DIR/$1.pid" pid
  [[ -f "$file" ]] || return 1
  pid="$(<"$file")"
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null && printf '%s' "$pid"
}

# Start a service in its own process group, logging to .test-stack/<name>/<service>.log.
#   $1 service   $2 working directory   $@ command (use `env K=V … cmd`)
start_service() {
  local name="$1" dir="$2"
  shift 2
  log "==> Starting $name (log: .test-stack/$STACK_NAME/$name.log)"
  set -m
  (cd "$dir" && exec nohup "$@") >"$STATE_DIR/$name.log" 2>&1 </dev/null &
  printf '%s' "$!" >"$STATE_DIR/$name.pid"
  set +m
}

# Stop a service and everything it started (its process group): TERM, then KILL after 20 s.
#   $1 service
stop_service() {
  local name="$1" pid i
  if pid="$(running_pid "$name")"; then
    log "==> Stopping $name"
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    for ((i = 0; i < 40; i++)); do
      kill -0 -- "-$pid" 2>/dev/null || break
      sleep 0.5
    done
    kill -KILL -- "-$pid" 2>/dev/null || true
  fi
  rm -f "$STATE_DIR/$name.pid"
}

# Does something already listen on 127.0.0.1:<port>?
port_busy() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
}

# Wait until a URL answers 2xx/3xx; fail early when the service's process has exited.
#   $1 service   $2 URL
wait_for() {
  local name="$1" url="$2" deadline=$((SECONDS + TIMEOUT))
  while ((SECONDS < deadline)); do
    if curl -fsS -o /dev/null --max-time 5 "$url" 2>/dev/null; then
      log "    $name answers on $url"
      return 0
    fi
    if [[ -f "$STATE_DIR/$name.pid" ]] && ! running_pid "$name" >/dev/null; then
      warn "$name exited before it answered. The end of its log:"
      tail -n 30 "$STATE_DIR/$name.log" >&2 || true
      return 1
    fi
    sleep 2
  done
  warn "$name did not answer on $url within ${TIMEOUT}s. The end of its log:"
  tail -n 30 "$STATE_DIR/$name.log" >&2 || true
  return 1
}

# A random 32-byte secret, base64.
random_secret() {
  node -e 'process.stdout.write(require("crypto").randomBytes(32).toString("base64"))'
}

# Resolve a Node package's file from a workspace (works whether yarn hoisted it or not).
#   $1 workspace dir   $2 module path
node_resolve() {
  node -e 'process.stdout.write(require.resolve(process.argv[2], {paths: [process.argv[1]]}))' "$1" "$2"
}

# ─── Database ────────────────────────────────────────────────────────────────────────────────────

db_up() {
  if [[ "$BACKEND" == "postgres" ]]; then
    log "==> Using PostgreSQL from APIOME_TEST_STACK_PG_URL: scratch database $DB_NAME"
    node "$DB_HELPER" create "$PG_URL" "$DB_NAME" "$MARKER" || return 1
    DATABASE_URL="$(node "$DB_HELPER" url "$PG_URL" "$DB_NAME")" || return 1
    # Without an address, the migration and the seed would go to the default local database.
    [[ -n "$DATABASE_URL" ]] || {
      warn "could not work out the address of $DB_NAME: nothing was migrated or seeded."
      return 1
    }
    return 0
  fi

  log "==> Starting PostgreSQL in Docker ($CONTAINER on 127.0.0.1:$DB_PORT)"
  if [[ -n "$(docker ps -aq --filter "name=^${CONTAINER}$")" ]]; then
    [[ "$(docker inspect -f '{{ index .Config.Labels "apiome.test-stack" }}' "$CONTAINER")" == "$STACK_NAME" ]] ||
      die "a container named $CONTAINER exists and the test stack did not create it: it will not touch it."
    docker start "$CONTAINER" >/dev/null
  else
    docker run -d --name "$CONTAINER" --label "apiome.test-stack=$STACK_NAME" \
      -p "127.0.0.1:$DB_PORT:5432" \
      -e POSTGRES_USER=postgres -e POSTGRES_HOST_AUTH_METHOD=trust -e "POSTGRES_DB=$DB_NAME" \
      "$DOCKER_IMAGE" >/dev/null
  fi
  local deadline=$((SECONDS + TIMEOUT))
  until docker exec "$CONTAINER" pg_isready -h 127.0.0.1 -U postgres -d "$DB_NAME" >/dev/null 2>&1; do
    ((SECONDS < deadline)) || {
      warn "PostgreSQL did not become ready within ${TIMEOUT}s."
      return 1
    }
    sleep 1
  done
  # No password: the container answers on 127.0.0.1 only and holds nothing but this stack's data.
  DATABASE_URL="postgresql://postgres@127.0.0.1:$DB_PORT/$DB_NAME"
}

# Remove the database this stack made — and nothing else.
db_down() {
  if [[ "$BACKEND" == "postgres" ]]; then
    [[ -n "$PG_URL" ]] || {
      warn "no APIOME_TEST_STACK_PG_URL: cannot reach the server to drop $DB_NAME."
      return 1
    }
    node "$DB_HELPER" drop "$PG_URL" "$DB_NAME" "$MARKER"
    return
  fi
  if ! docker_ready; then
    warn "Docker is not running: cannot remove $CONTAINER."
    return 1
  fi
  if [[ -n "$(docker ps -aq --filter "name=^${CONTAINER}$")" ]]; then
    if [[ "$(docker inspect -f '{{ index .Config.Labels "apiome.test-stack" }}' "$CONTAINER")" != "$STACK_NAME" ]]; then
      warn "container $CONTAINER was not created by the test stack: it was left alone."
      return 1
    fi
    log "==> Removing $CONTAINER and its data"
    docker rm -f -v "$CONTAINER" >/dev/null
  fi
}

# ─── Services ────────────────────────────────────────────────────────────────────────────────────

# Install the JavaScript workspaces once, on a clean clone.
ensure_node_modules() {
  [[ -d "$ROOT/node_modules" ]] && return 0
  log "==> Installing JavaScript dependencies (first run)"
  if command -v corepack >/dev/null 2>&1; then
    (cd "$ROOT" && corepack yarn install)
  else
    (cd "$ROOT" && yarn install)
  fi
}

migrate_and_seed() {
  log "==> Migrating $DB_NAME"
  (cd "$ROOT" && APIOME_DB_URL="$DATABASE_URL" node --import tsx apiome-db/src/cli.ts migrate) >"$STATE_DIR/migrate.log" 2>&1 || {
    warn "migration failed. The end of .test-stack/$STACK_NAME/migrate.log:"
    tail -n 30 "$STATE_DIR/migrate.log" >&2
    return 1
  }
  log "==> Loading the development seed"
  (cd "$ROOT" && NODE_ENV=development APIOME_DB_URL="$DATABASE_URL" \
    node --import tsx apiome-db/src/cli.ts seed --yes --i-know-this-is-a-scratch-database) >"$STATE_DIR/seed.log" 2>&1 || {
    warn "seeding failed. The end of .test-stack/$STACK_NAME/seed.log:"
    tail -n 30 "$STATE_DIR/seed.log" >&2
    return 1
  }
}

# ─── Metrics database (--with metrics) ────────────────────────────────────────────────────────────

# Start VictoriaMetrics, collecting this stack's REST API and PostgreSQL (and its worker and scheduler), and write the
# seeded history into it.
metrics_up() {
  # PostgreSQL's numbers, read with apiome-rest's packages.
  start_service pg-metrics "$ROOT/apiome-rest" env "DATABASE_URL=$DATABASE_URL" \
    uv run --frozen python "$PG_METRICS_SERVER" --port "$PG_METRICS_PORT"
  wait_for pg-metrics "http://127.0.0.1:$PG_METRICS_PORT/"
  local scrape="$STATE_DIR/metrics-scrape.yml" address="127.0.0.1:$METRICS_PORT"
  # The jobs are as in deploy/metrics/scrape.yml: the monitor API's queries name them. The instance of
  # `postgres` is the seeded history's, so its lines go on from there.
  printf '%s\n' \
    'global:' \
    '  scrape_interval: 15s' \
    '  scrape_timeout: 10s' \
    'scrape_configs:' \
    '  - job_name: rest' \
    '    metrics_path: /v1/internal/metrics' \
    '    static_configs:' \
    "      - targets: [\"127.0.0.1:$REST_PORT\"]" \
    '  - job_name: postgres' \
    '    metrics_path: /metrics' \
    '    static_configs:' \
    "      - targets: [\"127.0.0.1:$PG_METRICS_PORT\"]" \
    '        labels: {instance: "postgres-exporter:9187"}' >"$scrape"
  if [[ ",$WITH," == *",worker,"* ]]; then
    printf '%s\n' \
      '  - job_name: apiome-worker' \
      '    metrics_path: /metrics' \
      '    static_configs:' \
      "      - targets: [\"127.0.0.1:$WORKER_PORT\"]" \
      '  - job_name: apiome-scheduler' \
      '    metrics_path: /metrics' \
      '    static_configs:' \
      "      - targets: [\"127.0.0.1:$SCHEDULER_PORT\"]" >>"$scrape"
  fi
  # The UI, and each of Browse, the MCP server and the mock that runs: job in scrape.yml, port.
  local target
  for target in "ui studio $UI_METRICS_PORT" "browse browse $BROWSE_METRICS_PORT" \
    "mcp mcp $MCP_METRICS_PORT" "mock mock $MOCK_METRICS_PORT"; do
    local -a part
    read -ra part <<<"$target"
    [[ "${part[0]}" == "ui" || ",$WITH," == *",${part[0]},"* ]] || continue
    printf '%s\n' \
      "  - job_name: ${part[1]}" \
      '    metrics_path: /metrics' \
      '    static_configs:' \
      "      - targets: [\"127.0.0.1:${part[2]}\"]" >>"$scrape"
  done
  # As docker-compose.prod.yml starts it, but with a small memory limit: it shares this machine.
  local -a flags=(
    -retentionPeriod=60d "-httpListenAddr=$address" -selfScrapeInterval=15s
    -memory.allowedBytes=1GiB -search.latencyOffset=10s
    -promscrape.suppressScrapeErrors -loggerLevel=WARN
  )
  if [[ "$METRICS_BACKEND" == "binary" ]]; then
    # A history left by an `up` that failed would be written twice.
    rm -rf "$STATE_DIR/metrics-data"
    start_service metrics "$STATE_DIR" "$VICTORIA_METRICS_BIN" \
      "-storageDataPath=$STATE_DIR/metrics-data" "-promscrape.config=$scrape" "${flags[@]}"
  else
    log "==> Starting the metrics database in Docker ($METRICS_CONTAINER on $address)"
    if [[ -n "$(docker ps -aq --filter "name=^${METRICS_CONTAINER}$")" ]]; then
      [[ "$(docker inspect -f '{{ index .Config.Labels "apiome.test-stack" }}' "$METRICS_CONTAINER")" == "$STACK_NAME" ]] ||
        die "a container named $METRICS_CONTAINER exists and the test stack did not create it: it will not touch it."
      docker rm -f -v "$METRICS_CONTAINER" >/dev/null
    fi
    # The host's network: it listens on 127.0.0.1 only, and reaches REST there to collect it.
    docker run -d --name "$METRICS_CONTAINER" --label "apiome.test-stack=$STACK_NAME" --network host \
      -v "$scrape:/etc/victoriametrics/scrape.yml:ro" \
      "$METRICS_DOCKER_IMAGE" -storageDataPath=/storage \
      -promscrape.config=/etc/victoriametrics/scrape.yml "${flags[@]}" >/dev/null
  fi
  wait_for metrics "http://$address/health" || return 1
  log "==> Writing $METRICS_DAYS days of metrics history (log: .test-stack/$STACK_NAME/seed-metrics.log)"
  uv run --no-project python "$METRICS_SEEDER" --url "http://$address" --days "$METRICS_DAYS" \
    >"$STATE_DIR/seed-metrics.log" 2>&1 || {
    warn "writing the metrics history failed. The end of .test-stack/$STACK_NAME/seed-metrics.log:"
    tail -n 30 "$STATE_DIR/seed-metrics.log" >&2
    return 1
  }
  log "    $(tail -n 1 "$STATE_DIR/seed-metrics.log")"
}

# Remove the metrics database this stack made, and nothing else.
metrics_down() {
  stop_service metrics
  stop_service pg-metrics
  [[ "$METRICS_BACKEND" == "docker" ]] || return 0
  if ! docker_ready; then
    warn "Docker is not running: cannot remove $METRICS_CONTAINER."
    return 1
  fi
  if [[ -n "$(docker ps -aq --filter "name=^${METRICS_CONTAINER}$")" ]]; then
    if [[ "$(docker inspect -f '{{ index .Config.Labels "apiome.test-stack" }}' "$METRICS_CONTAINER")" != "$STACK_NAME" ]]; then
      warn "container $METRICS_CONTAINER was not created by the test stack: it was left alone."
      return 1
    fi
    log "==> Removing $METRICS_CONTAINER and its data"
    docker rm -f -v "$METRICS_CONTAINER" >/dev/null
  fi
}

# The backup directory REST reads: 30 nights of backup manifests, one of them missing, and a practised
# restore. Only the files the Operations page reads; there is no dump behind them.
backups_up() {
  log "==> Writing 30 nights of backup history to .test-stack/$STACK_NAME/backups"
  rm -rf "$STATE_DIR/backups"
  uv run --no-project python "$BACKUPS_SEEDER" --dir "$STATE_DIR/backups" >"$STATE_DIR/seed-backups.log" 2>&1 || {
    warn "writing the backup history failed. The end of .test-stack/$STACK_NAME/seed-backups.log:"
    tail -n 30 "$STATE_DIR/seed-backups.log" >&2
    return 1
  }
}

# A service's own metrics port with --with metrics, and nothing without it. MCP and the mock refuse a
# port that is set but empty, so they are given none.
#   $1 the port
metrics_port() {
  if [[ ",$WITH," == *",metrics,"* ]]; then printf '%s' "$1"; fi
}

# Start apiome-rest in one role. Every role reads the same settings.
#   $1 service   $2 role (APIOME_ROLE)   $3 port it listens on: the API's, or the role's health port
start_app_role() {
  # With --with metrics, REST answers the monitor API from the stack's metrics database.
  local metrics_url=""
  if [[ ",$WITH," == *",metrics,"* ]]; then metrics_url="http://127.0.0.1:$METRICS_PORT"; fi
  start_service "$1" "$ROOT/apiome-rest" env \
    "APIOME_METRICS_URL=$metrics_url" \
    "APIOME_BACKUP_DIR=$STATE_DIR/backups" \
    "DATABASE_URL=$DATABASE_URL" HOST=127.0.0.1 "PORT=$3" "APIOME_ROLE=$2" "APIOME_ROLE_HEALTH_PORT=$3" \
    "BETTER_AUTH_SECRET=$AUTH_SECRET" \
    "APIOME_UI_PUBLIC_URL=http://localhost:$UI_PORT" \
    "APIOME_CORS_ALLOWED_ORIGINS=http://localhost:$UI_PORT,http://localhost:$BROWSE_PORT" \
    "APIOME_MOCK_PUBLIC_BASE_URL=http://localhost:$MOCK_PORT" \
    "APIOME_MOCK_INTERNAL_BASE_URL=http://127.0.0.1:$MOCK_PORT" \
    "APIOME_MOCK_INTERNAL_TOKEN=$MOCK_TOKEN" \
    "APIOME_MOCK_CLIENT_ADDRESS_SECRET=$MOCK_TOKEN" \
    "ADMIN_PASSWORD=$DEV_ADMIN_PASSWORD" \
    "MONITOR_PASSWORD=$DEV_MONITOR_PASSWORD" \
    "APIOME_PROBE_TOKEN=$DEV_PROBE_TOKEN" \
    "APIOME_PRODUCT_USE_MIN_GROUP=${APIOME_PRODUCT_USE_MIN_GROUP:-1}" \
    "APIOME_HOSTING_BILL_MONTHLY_USD=${APIOME_HOSTING_BILL_MONTHLY_USD:-189}" \
    APIOME_DOCUMENT_STORE=db \
    uv run --frozen python -m app
}

# One process for everything, unless the worker and the scheduler run on their own.
start_rest() {
  local role=all
  if [[ ",$WITH," == *",worker,"* ]]; then role=api; fi
  start_app_role rest "$role" "$REST_PORT"
  wait_for rest "http://127.0.0.1:$REST_PORT/readyz"
}

start_worker() {
  start_app_role worker worker "$WORKER_PORT"
  start_app_role scheduler scheduler "$SCHEDULER_PORT"
  wait_for worker "http://127.0.0.1:$WORKER_PORT/readyz"
  wait_for scheduler "http://127.0.0.1:$SCHEDULER_PORT/readyz"
}

start_ui() {
  local next
  next="$(node_resolve "$ROOT/apiome-ui" next/dist/bin/next)"
  # `yarn dev` builds the GraphiQL test-drive bundle first (apiome-ui/scripts/run.sh); so does this.
  (cd "$ROOT/apiome-ui" && node scripts/build-test-drive.mjs) >"$STATE_DIR/ui-prebuild.log" 2>&1 || {
    warn "the UI's GraphiQL bundle did not build. See .test-stack/$STACK_NAME/ui-prebuild.log."
    return 1
  }
  start_service ui "$ROOT/apiome-ui" env \
    "DATABASE_URL=$DATABASE_URL" \
    "BETTER_AUTH_SECRET=$AUTH_SECRET" \
    "BETTER_AUTH_URL=http://localhost:$UI_PORT" \
    "NEXT_PUBLIC_REST_API_BASE_URL=http://localhost:$REST_PORT/v1" \
    "REST_API_BASE_URL=http://127.0.0.1:$REST_PORT/v1" \
    "NEXT_PUBLIC_BROWSE_URL=http://localhost:$BROWSE_PORT" \
    "APIOME_MOCK_PUBLIC_BASE_URL=http://localhost:$MOCK_PORT" \
    "ADMIN_PASSWORD=$DEV_ADMIN_PASSWORD" \
    "MONITOR_PASSWORD=$DEV_MONITOR_PASSWORD" \
    "APIOME_METRICS_PORT=$(metrics_port "$UI_METRICS_PORT")" \
    NEXT_PUBLIC_BETA_MODE= \
    node "$next" dev --port "$UI_PORT" --hostname 127.0.0.1
  wait_for ui "http://127.0.0.1:$UI_PORT/login"
}

start_browse() {
  local next
  next="$(node_resolve "$ROOT/apiome-browse" next/dist/bin/next)"
  start_service browse "$ROOT/apiome-browse" env \
    "DATABASE_URL=$DATABASE_URL" \
    "NEXT_PUBLIC_REST_API_BASE_URL=http://localhost:$REST_PORT/v1" \
    "APIOME_MOCK_PUBLIC_BASE_URL=http://localhost:$MOCK_PORT" \
    "APIOME_MOCK_CLIENT_ADDRESS_SECRET=$MOCK_TOKEN" \
    "BROWSE_PUBLIC_URL=http://localhost:$BROWSE_PORT" \
    "APIOME_METRICS_PORT=$(metrics_port "$BROWSE_METRICS_PORT")" \
    node "$next" dev --port "$BROWSE_PORT" --hostname 127.0.0.1
  wait_for browse "http://127.0.0.1:$BROWSE_PORT/"
}

start_mock() {
  local metrics
  metrics="$(metrics_port "$MOCK_METRICS_PORT")"
  start_service mock "$ROOT/apiome-mock" env \
    "APIOME_MOCK_DATABASE_URL=$DATABASE_URL" APIOME_MOCK_HTTP_HOST=127.0.0.1 "APIOME_MOCK_HTTP_PORT=$MOCK_PORT" \
    "APIOME_MOCK_INTERNAL_TOKEN=$MOCK_TOKEN" \
    "APIOME_MOCK_CLIENT_ADDRESS_SECRET=$MOCK_TOKEN" \
    ${metrics:+"APIOME_MOCK_METRICS_PORT=$metrics"} \
    uv run --frozen apiome-mock serve
  wait_for mock "http://127.0.0.1:$MOCK_PORT/health"
}

start_mcp() {
  local metrics
  metrics="$(metrics_port "$MCP_METRICS_PORT")"
  start_service mcp "$ROOT/apiome-mcp" env \
    "APIOME_MCP_DATABASE_URL=$DATABASE_URL" APIOME_MCP_HTTP_HOST=127.0.0.1 "APIOME_MCP_HTTP_PORT=$MCP_PORT" \
    "APIOME_MCP_INTERNAL_SECRET=$MCP_SECRET" \
    "APIOME_MCP_MOCK_PUBLIC_BASE_URL=http://localhost:$MOCK_PORT" \
    "APIOME_MCP_REST_INTERNAL_URL=http://127.0.0.1:$REST_PORT" \
    ${metrics:+"APIOME_MCP_METRICS_PORT=$metrics"} \
    uv run --frozen apiome-mcp serve --transport http
  wait_for mcp "http://127.0.0.1:$MCP_PORT/health"
}

# The public addresses of this stack, as the outside probe names them: one line for each service that
# runs, "<name> <the stand-in proxy's port> <the service's port> <the path to ask for>".
probe_addresses() {
  printf 'app %s %s /login\n' "$PROBE_PORT" "$UI_PORT"
  if [[ ",$WITH," == *",browse,"* ]]; then printf 'browse %s %s /\n' "$((PROBE_PORT + 1))" "$BROWSE_PORT"; fi
  printf 'api %s %s /livez\n' "$((PROBE_PORT + 2))" "$REST_PORT"
  if [[ ",$WITH," == *",mcp,"* ]]; then printf 'mcp %s %s /health\n' "$((PROBE_PORT + 3))" "$MCP_PORT"; fi
  if [[ ",$WITH," == *",mock,"* ]]; then printf 'mock %s %s /health\n' "$((PROBE_PORT + 4))" "$MOCK_PORT"; fi
}

# The stand-in proxy, and the probe that asks each address through it once a minute. The report goes
# straight to REST: with the proxy stopped, the probe still says that every address failed.
start_probe() {
  local name listen target path
  local -a pairs=() addresses=()
  while read -r name listen target path; do
    pairs+=("$listen=$target")
    addresses+=(--address "$name=http://127.0.0.1:$listen$path")
  done < <(probe_addresses)
  start_service proxy "$STATE_DIR" uv run --no-project python "$FRONT_PROXY" "${pairs[@]}"
  wait_for proxy "http://127.0.0.1:$PROBE_PORT/login"
  start_service probe "$STATE_DIR" env "APIOME_PROBE_TOKEN=$DEV_PROBE_TOKEN" \
    uv run --no-project python "$OUTSIDE_PROBE" --loop \
    --report-url "http://127.0.0.1:$REST_PORT/v1/admin/probe-readings" "${addresses[@]}"
}

# Open the quality report of the two published Orders API versions (010_test_stack.sql), which scores and
# stores them as opening it in the app does. Without a score the hourly count has no median quality score, and
# the Operations page says *No count* (OPS-1.11, #8182). A failure is worth a warning, not a stack.
score_seeded_versions() {
  local version
  for version in 00000000-0000-4000-8000-000000000031 00000000-0000-4000-8000-000000000032; do
    curl -fsS -o /dev/null --max-time 60 -H "X-API-Key: $SEED_API_KEY" \
      "http://127.0.0.1:$REST_PORT/v1/versions/$SEED_TENANT_SLUG/00000000-0000-4000-8000-000000000030/$version/lint" ||
      warn "no quality score for the seeded version $version: the Operations page shows no median until a report is opened."
  done
}

# Prove the printed credentials work: sign in to the UI, and list projects with the API key.
check_credentials() {
  local body
  if ! curl -fsS -o /dev/null --max-time 30 \
    -H 'Content-Type: application/json' -H "Origin: http://localhost:$UI_PORT" \
    -d "{\"email\":\"$SEED_EMAIL\",\"password\":\"$SEED_PASSWORD\"}" \
    "http://127.0.0.1:$UI_PORT/api/auth/sign-in/email"; then
    warn "signing in as $SEED_EMAIL failed. See .test-stack/$STACK_NAME/ui.log."
    return 1
  fi
  log "    signed in to the UI as $SEED_EMAIL"
  if ! body="$(curl -fsS --max-time 30 -H "X-API-Key: $SEED_API_KEY" \
    "http://127.0.0.1:$REST_PORT/v1/projects/$SEED_TENANT_SLUG")" ||
    [[ "$body" != *orders-api* ]]; then
    warn "the seeded API key did not list the seeded projects. See .test-stack/$STACK_NAME/rest.log."
    return 1
  fi
  log "    the API key lists the seeded projects of $SEED_TENANT_SLUG"
}

# Every service of this stack, in stop order.
ALL_SERVICES="probe proxy ui browse mcp mock worker scheduler rest"

summary() {
  local db
  if [[ "$BACKEND" == "postgres" ]]; then
    db="database $DB_NAME on the server in APIOME_TEST_STACK_PG_URL"
  else
    db="Docker container $CONTAINER"
  fi
  cat <<EOF

Apiome test stack "$STACK_NAME" is up ($db).

  UI         http://localhost:$UI_PORT
  REST API   http://localhost:$REST_PORT/v1
EOF
  if [[ ",$WITH," == *",browse,"* ]]; then log "  Browse     http://localhost:$BROWSE_PORT"; fi
  if [[ ",$WITH," == *",mock,"* ]]; then log "  Mock       http://localhost:$MOCK_PORT"; fi
  if [[ ",$WITH," == *",mcp,"* ]]; then log "  MCP        http://localhost:$MCP_PORT/mcp"; fi
  if [[ ",$WITH," == *",metrics,"* ]]; then log "  Metrics    http://127.0.0.1:$METRICS_PORT   ($METRICS_DAYS days of seeded history; the monitor API reads it)"; fi
  if [[ ",$WITH," == *",worker,"* ]]; then
    log "  Worker     http://127.0.0.1:$WORKER_PORT   (stop it: kill \"\$(cat .test-stack/$STACK_NAME/worker.pid)\")"
    log "  Scheduler  http://127.0.0.1:$SCHEDULER_PORT"
  fi
  if [[ ",$WITH," == *",probe,"* ]]; then
    log "  Probe      asks each address once a minute through the stand-in proxy on $PROBE_PORT and up"
    log "             (stop the proxy: kill \"\$(cat .test-stack/$STACK_NAME/proxy.pid)\")"
  fi
  cat <<EOF
  Database   $DATABASE_URL

Sign in      $SEED_EMAIL / $SEED_PASSWORD   (development account from the seed)
API key      $SEED_API_KEY
             (seeded for workspace $SEED_TENANT_SLUG; apiome-db/seed/dev/005_api_key.sql)
Admin        http://localhost:$UI_PORT/admin     password $DEV_ADMIN_PASSWORD
Monitor      http://localhost:$UI_PORT/monitor   password $DEV_MONITOR_PASSWORD

Point the CLI at it:
  APIOME_BASE_URL=http://localhost:$REST_PORT APIOME_API_KEY=$SEED_API_KEY APIOME_TENANT_ID=$SEED_TENANT_ID uv run --python 3.12 --project apiome-cli apiome projects list

Seeded data: workspace Acme Corp (acme-corp, Ada is Owner) with Pet Store (sample, published),
Orders API (1.0.0 and 1.1.0 published, 2.0.0 draft) and Legacy Billing (RAML, a beta format);
workspace Globex Inc (globex, Ada is Viewer) with Inventory API.

Stop it and remove its data:  scripts/test-stack.sh down
EOF
}

# ─── Commands ────────────────────────────────────────────────────────────────────────────────────

# Stop every service, remove the database, and (unless told to keep them) the state and logs.
#   $1 "keep-logs" to leave .test-stack/<name>/ for reading after a failed `up`
teardown() {
  local service status=0
  for service in $ALL_SERVICES; do
    stop_service "$service"
  done
  metrics_down || status=1
  db_down || status=1
  if [[ "${1:-}" == "keep-logs" ]]; then
    rm -rf "$STATE_FILE" "$STATE_DIR/metrics-data" "$STATE_DIR/backups"
  elif ((status == 0)); then
    rm -rf "$STATE_DIR"
    rmdir "$ROOT/.test-stack" 2>/dev/null || true
  fi
  return "$status"
}

# ERR trap of `up`: stop what it started, keep the logs, and fail.
on_up_failure() {
  trap - ERR
  set +eE
  warn "up failed: stopping what it started. Logs stay in .test-stack/$STACK_NAME/."
  teardown keep-logs
  exit 1
}

cmd_up() {
  WITH=""
  while (($#)); do
    case "$1" in
      --with) WITH="${2:-}"; shift 2 || die "--with needs a list, e.g. --with browse,mock,mcp" ;;
      --with=*) WITH="${1#--with=}"; shift ;;
      -h | --help) usage; return 0 ;;
      *) die "unknown option for up: $1 (see scripts/test-stack.sh --help)" ;;
    esac
  done
  local item
  for item in ${WITH//,/ }; do
    [[ " $OPTIONAL_SERVICES " == *" $item "* ]] || die "unknown service \"$item\" in --with: choose from browse, mock, mcp, metrics, worker, probe."
  done
  if [[ ",$WITH," == *",probe,"* && ",$WITH," != *",metrics,"* ]]; then
    die "--with probe needs metrics too: the probe's readings are written to the metrics database. Use --with metrics,probe."
  fi

  refuse_production
  choose_backend
  if [[ ",$WITH," == *",metrics,"* ]]; then choose_metrics_backend; fi

  if load_state; then
    die "stack \"$STACK_NAME\" is already up (or was not taken down). Run scripts/test-stack.sh down first."
  fi
  command -v node >/dev/null 2>&1 || die "Needs Node.js 20 or later: https://nodejs.org/"
  command -v uv >/dev/null 2>&1 || die "Needs uv to run the Python services: https://docs.astral.sh/uv/getting-started/installation/"
  command -v curl >/dev/null 2>&1 || die "Needs curl to check that the services answer."

  # One Next.js dev server per checkout: two would share apiome-ui/.next.
  local other
  for other in "$ROOT"/.test-stack/*/; do
    [[ -d "$other" && "$(basename "$other")" != "$STACK_NAME" ]] || continue
    if [[ -f "$other/ui.pid" ]] && kill -0 "$(<"$other/ui.pid")" 2>/dev/null; then
      die "stack \"$(basename "$other")\" already runs from this checkout. Start the second one from another clone (the UI's build folder cannot be shared)."
    fi
  done

  local port var vars="UI_PORT REST_PORT"
  for item in ${WITH//,/ }; do
    vars="$vars $(printf '%s' "$item" | tr '[:lower:]' '[:upper:]')_PORT"
  done
  if [[ ",$WITH," == *",worker,"* ]]; then vars="$vars SCHEDULER_PORT"; fi
  if [[ "$BACKEND" == "docker" ]]; then vars="$vars DB_PORT"; fi
  if [[ ",$WITH," == *",metrics,"* ]]; then
    vars="$vars PG_METRICS_PORT UI_METRICS_PORT"
    for item in browse mcp mock; do
      if [[ ",$WITH," == *",$item,"* ]]; then vars="$vars $(printf '%s' "$item" | tr '[:lower:]' '[:upper:]')_METRICS_PORT"; fi
    done
  fi
  for var in $vars; do
    port="${!var}"
    port_busy "$port" && die "port $port is in use. Set APIOME_TEST_STACK_$var, or APIOME_TEST_STACK_PORT_OFFSET, to another."
  done
  if [[ ",$WITH," == *",probe,"* ]]; then
    # The stand-in proxy's other ports: one for each service that runs, after the first.
    while read -r _ port _; do
      port_busy "$port" && die "port $port is in use: the stand-in proxy listens from APIOME_TEST_STACK_PROBE_PORT ($PROBE_PORT) up. Set it, or APIOME_TEST_STACK_PORT_OFFSET, to another."
    done < <(probe_addresses)
  fi

  # Fresh secrets per stack: the UI and REST share the first, REST and the mock the second.
  AUTH_SECRET="$(random_secret)"
  MOCK_TOKEN="$(random_secret)"
  MCP_SECRET="$(random_secret)"
  DATABASE_URL=""
  mkdir -p "$STATE_DIR"
  save_state

  set -E
  trap on_up_failure ERR

  ensure_node_modules
  db_up
  save_state
  migrate_and_seed
  if [[ ",$WITH," == *",metrics,"* ]]; then metrics_up; fi
  backups_up
  start_rest
  # Before the first product-use count, a minute after REST starts.
  if [[ ",$WITH," == *",metrics,"* ]]; then score_seeded_versions; fi
  if [[ ",$WITH," == *",worker,"* ]]; then start_worker; fi
  if [[ ",$WITH," == *",mock,"* ]]; then start_mock; fi
  if [[ ",$WITH," == *",mcp,"* ]]; then start_mcp; fi
  start_ui
  if [[ ",$WITH," == *",browse,"* ]]; then start_browse; fi
  if [[ ",$WITH," == *",probe,"* ]]; then start_probe; fi
  log "==> Checking the sign-in and the API key"
  check_credentials
  trap - ERR
  set +E
  summary
}

cmd_down() {
  refuse_production
  if ! load_state; then
    # No state (never up, or lost): still remove what the settings point at, if it is ours.
    if [[ -n "$PG_URL" ]]; then
      BACKEND="postgres"
    elif docker_ready; then
      BACKEND="docker"
      METRICS_BACKEND="docker"
    else
      log "Nothing to take down for stack \"$STACK_NAME\"."
      return 0
    fi
  fi
  teardown
  log "Stack \"$STACK_NAME\" is down: no process, container or database left."
}

cmd_status() {
  if ! load_state; then
    log "Stack \"$STACK_NAME\" is not up."
    return 1
  fi
  local service url pid all=0
  log "Stack \"$STACK_NAME\" ($BACKEND database $DB_NAME):"
  # The worker's option starts two services, and so do the metrics database's and the probe's.
  local with=",$WITH,"
  with="${with/,worker,/,worker,scheduler,}"
  with="${with/,probe,/,proxy,probe,}"
  if [[ "$with" == *",metrics,"* ]]; then with="${with}pg-metrics,"; fi
  for service in rest ui ${with//,/ }; do
    case "$service" in
      rest) url="http://127.0.0.1:$REST_PORT/readyz" ;;
      ui) url="http://127.0.0.1:$UI_PORT/login" ;;
      browse) url="http://127.0.0.1:$BROWSE_PORT/" ;;
      mock) url="http://127.0.0.1:$MOCK_PORT/health" ;;
      mcp) url="http://127.0.0.1:$MCP_PORT/health" ;;
      worker) url="http://127.0.0.1:$WORKER_PORT/readyz" ;;
      scheduler) url="http://127.0.0.1:$SCHEDULER_PORT/readyz" ;;
      metrics) url="http://127.0.0.1:$METRICS_PORT/health" ;;
      pg-metrics) url="http://127.0.0.1:$PG_METRICS_PORT/" ;;
      proxy) url="http://127.0.0.1:$PROBE_PORT/login" ;;
      probe) url="" ;;
    esac
    if [[ "$service" == "probe" ]]; then
      # It listens nowhere: it runs, or it does not.
      if pid="$(running_pid probe)"; then
        log "  probe: running (pid $pid), asks each address once a minute"
      else
        log "  probe: stopped"
        all=1
      fi
      continue
    fi
    if [[ "$service" == "metrics" && "$METRICS_BACKEND" == "docker" ]]; then
      # A container has no pid file: it runs when it answers.
      if curl -fsS -o /dev/null --max-time 5 "$url" 2>/dev/null; then
        log "  metrics: running (container $METRICS_CONTAINER), answers on ${url%/*}"
      else
        log "  metrics: not answering on $url"
        all=1
      fi
      continue
    fi
    if pid="$(running_pid "$service")" && curl -fsS -o /dev/null --max-time 5 "$url" 2>/dev/null; then
      log "  $service: running (pid $pid), answers on ${url%/*}"
    elif pid="$(running_pid "$service")"; then
      log "  $service: running (pid $pid) but not answering on $url"
      all=1
    else
      log "  $service: stopped"
      all=1
    fi
  done
  log "  sign in: $SEED_EMAIL / $SEED_PASSWORD   API key: $SEED_API_KEY"
  return "$all"
}

main() {
  local command="${1:-}"
  [[ $# -gt 0 ]] && shift
  case "$command" in
    up) load_settings; cmd_up "$@" ;;
    down) load_settings; cmd_down ;;
    status) load_settings; cmd_status ;;
    -h | --help | help) usage ;;
    "") usage; exit 2 ;;
    *) warn "unknown command \"$command\"."; usage >&2; exit 2 ;;
  esac
}

main "$@"
