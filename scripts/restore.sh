#!/usr/bin/env bash
# Restore a custom-format dump into a database.
#
#   DATABASE_URL=postgresql://postgres:secret@db:5432/cortex_restore \
#     ./scripts/restore.sh backups/cortex-20260101T000000Z.dump
#
# Restores into an empty database. It refuses to run against a database that
# already has tables unless --force is passed, so a restore never overwrites
# production by accident.
set -euo pipefail

FORCE=0
if [[ "${1:-}" == "--force" ]]; then
  FORCE=1
  shift
fi
DUMP="${1:?usage: restore.sh [--force] <dump file>}"

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is not set" >&2
  exit 3
fi
[[ -f "$DUMP" ]] || { echo "no such dump: $DUMP" >&2; exit 4; }

if [[ -f "${DUMP}.sha256" ]]; then
  echo "verifying checksum"
  if command -v sha256sum > /dev/null; then
    sha256sum --check --status "${DUMP}.sha256"
  else
    EXPECTED="$(cut -d' ' -f1 "${DUMP}.sha256")"
    ACTUAL="$(shasum -a 256 "$DUMP" | cut -d' ' -f1)"
    [[ "$EXPECTED" == "$ACTUAL" ]]
  fi || { echo "checksum mismatch" >&2; exit 5; }
fi

EXISTING="$(psql "$DATABASE_URL" -tAc \
  "select count(*) from information_schema.tables where table_schema='public'")"
if [[ "$EXISTING" != "0" && "$FORCE" != "1" ]]; then
  echo "target database already has ${EXISTING} tables; pass --force to restore anyway" >&2
  exit 6
fi

pg_restore --no-owner --no-privileges --clean --if-exists --dbname="$DATABASE_URL" "$DUMP"
echo "restore complete; run: alembic upgrade head"

psql "$DATABASE_URL" -c "select version_num from alembic_version"
