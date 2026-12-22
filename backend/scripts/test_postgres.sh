#!/usr/bin/env bash
# Postgres test gate: run the same test suite on PostgreSQL, not SQLite.
#
# Usage: bash backend/scripts/test_postgres.sh
#
# It uses, in order:
#   1. KLIPPD_TEST_DATABASE_URL if set (a ready Postgres database);
#   2. Docker Compose if docker is installed;
#   3. a local PostgreSQL install (initdb/pg_ctl) in a temp folder on port 55432.
set -euo pipefail

cd "$(dirname "$0")/.."
PY="${PYTHON:-../.venv/Scripts/python.exe}"
if [ ! -x "$PY" ]; then PY="${PYTHON:-python}"; fi

run_suite() {
  export KLIPPD_STORAGE_PROVIDER="local"
  export KLIPPD_SECRET_KEY="test-secret-key-0123456789-abcdefghijklmnop"
  export KLIPPD_RATE_LIMIT_ENABLED="false"
  echo "Applying migrations on PostgreSQL..."
  "$PY" -m alembic upgrade head
  echo "Running tests on PostgreSQL ($KLIPPD_TEST_DATABASE_URL)..."
  KLIPPD_TEST_DATABASE_URL="$KLIPPD_TEST_DATABASE_URL" "$PY" -m pytest -q
}

if [ -n "${KLIPPD_TEST_DATABASE_URL:-}" ]; then
  run_suite
  exit 0
fi

if command -v docker >/dev/null 2>&1 && [ -f ../docker-compose.yml ] && docker info >/dev/null 2>&1; then
  echo "Starting PostgreSQL with Docker Compose..."
  docker compose -f ../docker-compose.yml up -d postgres minio
  for _ in $(seq 1 30); do
    if docker compose -f ../docker-compose.yml exec -T postgres pg_isready -U klippd >/dev/null 2>&1; then break; fi
    sleep 1
  done
  export KLIPPD_DATABASE_URL="postgresql+psycopg://klippd:klippd@127.0.0.1:5432/klippd"
  export KLIPPD_TEST_DATABASE_URL="$KLIPPD_DATABASE_URL"
  run_suite
  exit 0
fi

# Local PostgreSQL install in a temp folder.
PG_BIN=""
for dir in "/c/Program Files/PostgreSQL"/*/bin /usr/lib/postgresql/*/bin /usr/local/pgsql/bin; do
  if [ -x "$dir/initdb" ] || [ -x "$dir/initdb.exe" ]; then PG_BIN="$dir"; break; fi
done
if [ -z "$PG_BIN" ]; then
  echo "No PostgreSQL found. Set KLIPPD_TEST_DATABASE_URL, or install Docker or PostgreSQL."
  exit 1
fi

EXE=""
if [ -x "$PG_BIN/initdb.exe" ]; then EXE=".exe"; fi
PORT="${KLIPPD_TEST_PG_PORT:-55432}"
PGDATA="$(mktemp -d "${TMPDIR:-/tmp}/klippd-pg-XXXXXX")"
LOGFILE="$PGDATA/postgres.log"

cleanup() {
  "$PG_BIN/pg_ctl$EXE" -D "$PGDATA" -m fast stop >/dev/null 2>&1 || true
  rm -rf "$PGDATA" 2>/dev/null || true
}
trap cleanup EXIT

echo "Starting a temporary PostgreSQL cluster in $PGDATA on port $PORT..."
"$PG_BIN/initdb$EXE" -D "$PGDATA" -U klippd --auth=trust --encoding=UTF8 >/dev/null
"$PG_BIN/pg_ctl$EXE" -D "$PGDATA" -l "$LOGFILE" -o "-p $PORT -c listen_addresses=127.0.0.1" start >/dev/null
for _ in $(seq 1 30); do
  if "$PG_BIN/pg_isready$EXE" -h 127.0.0.1 -p "$PORT" -U klippd -d postgres >/dev/null 2>&1; then break; fi
  sleep 1
done
"$PG_BIN/createdb$EXE" -h 127.0.0.1 -p "$PORT" -U klippd klippd_test

export KLIPPD_DATABASE_URL="postgresql+psycopg://klippd@127.0.0.1:$PORT/klippd_test"
export KLIPPD_TEST_DATABASE_URL="$KLIPPD_DATABASE_URL"
run_suite
