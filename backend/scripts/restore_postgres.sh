#!/usr/bin/env bash
# Restore a dump made by backup_postgres.sh.
#
# Usage:
#   bash backend/scripts/restore_postgres.sh BACKUP.sql.gz --yes
#
# It uses KLIPPD_DATABASE_URL when set. Otherwise it stops api and worker in
# the production compose stack, restores through the postgres service, and
# starts api and worker again. Restore replaces database objects.
set -euo pipefail
cd "$(dirname "$0")/../.."

FILE="${1:-}"
if [ -z "$FILE" ] || [ ! -f "$FILE" ]; then
  echo "Usage: bash backend/scripts/restore_postgres.sh BACKUP.sql.gz --yes" >&2
  exit 1
fi
if [ "${2:-}" != "--yes" ]; then
  echo "Restore replaces the database. Run again with --yes." >&2
  exit 1
fi
gzip -t "$FILE"

if [ -n "${KLIPPD_DATABASE_URL:-}" ]; then
  URL="${KLIPPD_DATABASE_URL/postgresql+psycopg:\/\//postgresql:\/\/}"
  gzip -dc "$FILE" | psql "$URL" -v ON_ERROR_STOP=1
elif command -v docker >/dev/null 2>&1 && [ -f docker-compose.prod.yml ] && [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
  docker compose -f docker-compose.prod.yml stop api worker >/dev/null 2>&1 || true
  gzip -dc "$FILE" | docker compose -f docker-compose.prod.yml exec -T postgres \
    psql -U "${POSTGRES_USER:-klippd}" -d "${POSTGRES_DB:-klippd}" -v ON_ERROR_STOP=1
  docker compose -f docker-compose.prod.yml start api worker
else
  echo "Set KLIPPD_DATABASE_URL, or run this on the server with Docker and .env." >&2
  exit 1
fi

echo "Restore finished from: $FILE"
