#!/usr/bin/env bash
# Nightly database backup: custom-format dump, verified, checksummed, rotated.
#
#   DATABASE_URL=postgresql://postgres:secret@db:5432/cortex ./scripts/backup.sh [outdir]
#
# Exit codes: 0 ok, 1 dump failed, 2 verification failed, 3 no database URL.
set -euo pipefail

OUT_DIR="${1:-${BACKUP_DIR:-./backups}}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DUMP="${OUT_DIR}/cortex-${STAMP}.dump"

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL is not set" >&2
  exit 3
fi

mkdir -p "$OUT_DIR"

echo "backing up to ${DUMP}"
if ! pg_dump --format=custom --no-owner --no-privileges --file="$DUMP" "$DATABASE_URL"; then
  echo "pg_dump failed" >&2
  rm -f "$DUMP"
  exit 1
fi

# A dump is only useful if it lists its contents; verify the archive.
if ! pg_restore --list "$DUMP" > /dev/null; then
  echo "dump verification failed: archive is unreadable" >&2
  exit 2
fi

sha256() {
  if command -v sha256sum > /dev/null; then
    sha256sum "$@"
  else
    shasum -a 256 "$@"
  fi
}

sha256 "$DUMP" > "${DUMP}.sha256"
SIZE="$(du -h "$DUMP" | cut -f1)"
echo "ok ${DUMP} (${SIZE})"

find "$OUT_DIR" -name 'cortex-*.dump*' -type f -mtime "+${RETENTION_DAYS}" -print -delete
