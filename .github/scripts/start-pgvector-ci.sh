#!/usr/bin/env bash
#
# Start a pgvector PostgreSQL container for a CI job on the shared self-hosted runner and wait
# until it is healthy (RCM-31, #7662; used by .github/workflows/apiome-mcp.yml).
#
# A `services:` block maps a fixed host port, and two concurrent runs on this runner collide
# ("port is already allocated"), so the container binds a randomly chosen free host port instead.
# The caller removes it in an always() step (`docker rm -f "$container"`).
#
# Usage: start-pgvector-ci.sh <container-name> [docker-network]
#   With a network, the container joins it under the alias `postgres` (port 5432), so another
#   container on that network reaches it at postgres:5432.
#
# Reads POSTGRES_DB, POSTGRES_USER and POSTGRES_PASSWORD from the environment.
# Appends PG_HOST_PORT=<port> to $GITHUB_ENV (or prints it when GITHUB_ENV is unset).

set -euo pipefail

container="${1:?usage: start-pgvector-ci.sh <container-name> [docker-network]}"
network="${2:-}"
: "${POSTGRES_DB:?}" "${POSTGRES_USER:?}" "${POSTGRES_PASSWORD:?}"

# Same image family as docker-compose.yml: PostgreSQL 16 with the `vector` extension.
image="pgvector/pgvector:pg16-bookworm"

pick_free_port() {
  python3 -c 'import socket; s=socket.socket(); s.bind(("", 0)); print(s.getsockname()[1]); s.close()'
}

network_args=()
if [ -n "$network" ]; then
  network_args=(--network "$network" --network-alias postgres)
fi

started=""
for attempt in $(seq 1 10); do
  port="$(pick_free_port)"
  echo "Attempt ${attempt}: starting ${image} as ${container} on host port ${port}"
  # Memory capped for the shared runner.
  if docker run -d \
      --name "$container" \
      --memory 1g \
      ${network_args[@]+"${network_args[@]}"} \
      -e POSTGRES_DB="$POSTGRES_DB" \
      -e POSTGRES_USER="$POSTGRES_USER" \
      -e POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
      -p "${port}:5432" \
      --health-cmd "pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}" \
      --health-interval 5s --health-timeout 5s --health-retries 20 \
      "$image" >/dev/null 2>docker-run.err; then
    started="yes"
    break
  fi
  echo "Could not start on port ${port}:"; cat docker-run.err || true
  docker rm -f "$container" >/dev/null 2>&1 || true
  sleep 1
done
rm -f docker-run.err
[ -n "$started" ] || { echo "Failed to start PostgreSQL after 10 attempts" >&2; exit 1; }

if [ -n "${GITHUB_ENV:-}" ]; then
  echo "PG_HOST_PORT=${port}" >> "$GITHUB_ENV"
else
  echo "PG_HOST_PORT=${port}"
fi

for i in $(seq 1 60); do
  status="$(docker inspect --format '{{.State.Health.Status}}' "$container" 2>/dev/null || echo unknown)"
  echo "Health check ${i}: ${status}"
  [ "$status" = "healthy" ] && exit 0
  sleep 2
done
echo "PostgreSQL did not become healthy in time" >&2
docker logs "$container" || true
exit 1
