# Backup and Restore Results — Phase 8

## Automated check

```bash
cd backend
python3 scripts/backup_restore_check.py \
  --source-url postgresql://postgres:postgres@localhost:5432/cortex
```

Output (run 2026-11-27, 5.06 s):

```
1. dumping cortex
   dump ok (142 KiB)
2. creating scratch database cortex_restore_check
3. restoring
4. comparing
   50 tables, revision 0008_hardening_phase8
restore check passed
```

The check dumps the source, creates a scratch database, restores, compares the
Alembic revision and every table's row count, and drops the scratch database. It
exits non-zero on any mismatch.

## Scripts, exercised directly

| Script | Run | Result |
|---|---|---|
| `scripts/backup.sh` | `DATABASE_URL=postgresql://…/cortex ./scripts/backup.sh /tmp/bk` | `ok … (144K)`, dump verified with `pg_restore --list`, `.sha256` written |
| `scripts/restore.sh` | `DATABASE_URL=…/cortex_restore_test2 ./scripts/restore.sh --force /tmp/bk/cortex-20261127T084549Z.dump` | `verifying checksum`, `restore complete`, revision `0008_hardening_phase8` |

Both scripts were made executable (`chmod +x`) — they previously shipped mode
644 and `./scripts/backup.sh` failed with "Permission denied".

## Fixes made during this verification

- **Checksum portability.** `sha256sum` was called unconditionally; macOS has no
  `sha256sum`, so backup and restore both failed there at the checksum step.
  `backup.sh` now uses `sha256sum` when present and `shasum -a 256` otherwise;
  `restore.sh` verifies with `sha256sum --check` or compares against
  `shasum -a 256` output. The fallback was exercised by running the restore with
  `sha256sum` absent from `PATH` — checksum verified, restore completed.
- **Executable bit** added to `backup.sh`, `restore.sh`, `init_env.sh`.

## What is still unverified

The macOS path for these scripts is implemented but not executed on macOS (no
hardware) — see `audit/MACOS_COMPATIBILITY.md`. On Linux both the GNU and the
`shasum` fallback paths ran successfully.
