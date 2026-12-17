#!/usr/bin/env bash
# Dump the Klippd PostgreSQL database to a gzip file with pg_dump.
#
# Usage:
#   bash backend/scripts/backup_postgres.sh [output-dir]
#
# It uses KLIPPD_DATABASE_URL when set. Otherwise it uses the postgres
# service from docker-compose.prod.yml and reads .env in the repo root.
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT_DIR="${1:-backups}"
mkdir -p "$OUT_DIR"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
FILE="$OUT_DIR/klippd-db-$STAMP.sql.gz"

if [ -n "${KLIPPD_DATABASE_URL:-}" ]; then
  URL="${KLIPPD_DATABASE_URL/postgresql+psycopg:\/\//postgresql:\/\/}"
  pg_dump "$URL" --no-owner --no-privileges --clean --if-exists | gzip > "$FILE"
elif command -v docker >/dev/null 2>&1 && [ -f docker-compose.prod.yml ] && [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
  docker compose -f docker-compose.prod.yml exec -T postgres \
    pg_dump -U "${POSTGRES_USER:-klippd}" -d "${POSTGRES_DB:-klippd}" \
      --no-owner --no-privileges --clean --if-exists | gzip > "$FILE"
else
  echo "Set KLIPPD_DATABASE_URL, or run this on the server with Docker and .env." >&2
  exit 1
fi

if [ ! -s "$FILE" ]; then
  echo "Backup failed: the dump is empty." >&2
  rm -f "$FILE"
  exit 1
fi
echo "Backup written: $FILE"
echo "Check it with: gzip -t \"$FILE\""
