# Backup and Recovery

## What must be backed up

| Item | Where | Why |
|---|---|---|
| PostgreSQL database | `db` service / `DATABASE_URL` | Documents metadata, chunks, embeddings, graph, memory, jobs, users |
| Uploaded originals | `STORAGE_DIR` (container `/data/storage`, volume `api_storage`) | Raw files; the database stores only hashes and paths |
| Configuration | `.env` (secrets) | `SECRET_KEY`, `POSTGRES_PASSWORD`; keep in a password manager, not in the dump |

Redis holds only cache and rate-limit state and is not backed up.

## Automated backup

```bash
DATABASE_URL=postgresql://postgres:secret@db:5432/cortex ./scripts/backup.sh
```

`backup.sh` writes `backups/cortex-<UTC timestamp>.dump` in custom format,
verifies the archive with `pg_restore --list`, writes a `.sha256` checksum, and
deletes dumps older than `BACKUP_RETENTION_DAYS` (default 14). Exit codes:
`0` ok, `1` dump failed, `2` verification failed, `3` no database URL. In the
Compose stack `./backups` is mounted into the `db` container at `/backups`, so a
nightly cron or systemd timer can run it inside the container:

```bash
docker compose exec -T db sh -c 'pg_dump --format=custom --no-owner \
  --no-privileges --file=/backups/cortex-$(date -u +%Y%m%dT%H%M%SZ).dump \
  -U "$POSTGRES_USER" "$POSTGRES_DB"'
```

Copy dumps off the host (object storage or another machine). A backup that lives
only on the database host is not a backup.

Files: snapshot `STORAGE_DIR` with `tar` or `rsync` on the same schedule. The
database dump references file paths; restoring the database without the files
leaves documents marked ready with no original.

## Restore

1. Stop writes: `docker compose stop api worker`.
2. Restore the database into an empty database (the script refuses a non-empty
   target unless `--force`):

```bash
DATABASE_URL=postgresql://postgres:secret@db:5432/cortex_restore \
  ./scripts/restore.sh backups/cortex-20260101T000000Z.dump
```

   The script verifies the `.sha256` when present, checks the archive, and
   refuses to run against a database that already has tables without `--force`.
3. Apply migrations if the dump predates the current code:
   `cd backend && alembic upgrade head`.
4. Restore `STORAGE_DIR` from the file snapshot.
5. Start the stack and confirm: `curl -fsS localhost:8000/api/v1/readyz`.

## Proof that a backup restores

```bash
cd backend
python3 scripts/backup_restore_check.py \
  --source-url postgresql://postgres:postgres@localhost:5432/cortex
```

The check dumps the source, restores into `<name>_restore_check`, compares the
Alembic revision and the row count of every table, then drops the scratch
database. It exits non-zero on any mismatch. Last run on this project:

```
1. dumping cortex
   dump ok (142 KiB)
2. creating scratch database cortex_restore_check
3. restoring
4. comparing
   50 tables, revision 0008_hardening_phase8
restore check passed
```

Run it after every schema change and before every release; a backup nobody has
restored is an untested backup.

## Recovery scenarios

| Scenario | Action |
|---|---|
| Worker crashed mid-ingestion | Restart the worker; it requeues jobs whose lease expired and marks stale ones for retry. No manual SQL. |
| Database lost | Provision a new `db`, restore the latest dump, restore files, `alembic upgrade head`, start. |
| Bad deployment | `docker compose down` then `up -d` on the previous image tag; migrations are forward-only, so keep the pre-deploy dump until the new version is proven. |
| Corrupted document row | Re-run `POST /documents/{id}/reindex`; the original file is still in storage. |
| Accidental deletion | Restore the database into a scratch database, export the affected rows, re-insert; files come from the storage snapshot. |
