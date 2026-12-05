#!/usr/bin/env bash
# Start everything needed for local development: database, cache, migrations,
# API and web. Stops the API when the web process exits.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

if [[ ! -f .env ]]; then
  echo "Creating .env from .env.example"
  cp .env.example .env
fi
set -a
# shellcheck disable=SC1091
. ./.env
set +a

start_database() {
  if pg_isready -q 2>/dev/null; then
    echo "database: already running"
    return
  fi
  if command -v pg_ctlcluster >/dev/null 2>&1; then
    for version in 18 17 16 15 14; do
      if sudo -n pg_ctlcluster "$version" main start 2>/dev/null; then
        echo "database: started cluster $version"
        return
      fi
    done
  fi
  if command -v docker >/dev/null 2>&1; then
    docker compose up -d db
    echo "database: started with docker compose"
    return
  fi
  echo "database: could not start it; start it manually and rerun" >&2
  exit 1
}

start_cache() {
  if redis-cli ping >/dev/null 2>&1; then
    echo "cache: already running"
    return
  fi
  if command -v redis-server >/dev/null 2>&1; then
    redis-server --daemonize yes
    echo "cache: started redis"
  else
    echo "cache: redis not installed; the API will use in-process state" >&2
  fi
}

wait_for_api() {
  for _ in $(seq 1 60); do
    if curl -fsS http://127.0.0.1:8000/api/v1/healthz >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

start_database
start_cache

echo "applying migrations"
(cd backend && python3 -m alembic upgrade head)

api_log="$(mktemp -t cortex-api.XXXXXX.log)"
(cd backend && exec python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload) >"$api_log" 2>&1 &
api_pid=$!
trap 'kill "$api_pid" 2>/dev/null || true' EXIT

if ! wait_for_api; then
  echo "API did not become ready; last log lines:" >&2
  tail -20 "$api_log" >&2
  exit 1
fi
echo "api: http://127.0.0.1:8000/api/docs (log: $api_log)"

exec npm run dev
