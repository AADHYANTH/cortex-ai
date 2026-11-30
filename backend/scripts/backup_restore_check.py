"""Prove the backup is restorable: dump, restore into a scratch database, compare.

    python scripts/backup_restore_check.py --source-url postgresql://postgres:secret@db:5432/cortex

Creates a throwaway database (``<name>_restore_check``), restores the dump there,
compares the migration revision and row counts of every table, then drops it.
Exits 0 only when the restored copy matches the source.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


def counts(url: str) -> dict[str, int]:
    query = (
        "select relname from pg_class c join pg_namespace n on n.oid=c.relnamespace "
        "where n.nspname='public' and c.relkind='r' order by relname"
    )
    tables = run(["psql", url, "-tAc", query]).stdout.split()
    result: dict[str, int] = {}
    for table in tables:
        value = run(["psql", url, "-tAc", f'select count(*) from "{table}"']).stdout.strip()
        result[table] = int(value or 0)
    return result


def revision(url: str) -> str:
    return run(["psql", url, "-tAc", "select version_num from alembic_version"]).stdout.strip()


def client_args(parsed) -> list[str]:
    return [
        "-h",
        parsed.hostname or "localhost",
        "-p",
        str(parsed.port or 5432),
        "-U",
        parsed.username or "postgres",
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--dump-dir", default="")
    parser.add_argument("--keep", action="store_true", help="keep the scratch database")
    args = parser.parse_args()
    if not args.source_url:
        print("--source-url or DATABASE_URL is required", file=sys.stderr)
        return 2
    for tool in ("pg_dump", "pg_restore", "psql", "createdb", "dropdb"):
        if shutil.which(tool) is None:
            print(f"missing tool: {tool}", file=sys.stderr)
            return 2

    parsed = urlparse(args.source_url)
    source_db = parsed.path.lstrip("/")
    scratch_db = f"{source_db}_restore_check"
    db_url = (
        f"postgresql://{parsed.username}:{parsed.password}"
        f"@{parsed.hostname}:{parsed.port or 5432}/{scratch_db}"
    )
    workdir = Path(args.dump_dir or tempfile.mkdtemp(prefix="cortex-backup-"))
    workdir.mkdir(parents=True, exist_ok=True)
    dump = workdir / f"{source_db}-restore-check.dump"
    failures: list[str] = []

    print(f"1. dumping {source_db}")
    run(
        [
            "pg_dump",
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            f"--file={dump}",
            args.source_url,
        ]
    )
    run(["pg_restore", "--list", str(dump)])
    print(f"   dump ok ({dump.stat().st_size // 1024} KiB)")

    try:
        print(f"2. creating scratch database {scratch_db}")
        env = {**os.environ, "PGPASSWORD": parsed.password or ""}
        run(["dropdb", "--if-exists", "--force", *client_args(parsed), scratch_db], env=env)
        run(["createdb", *client_args(parsed), scratch_db], env=env)
        print("3. restoring")
        run(
            [
                "pg_restore",
                *client_args(parsed),
                "--no-owner",
                "--no-privileges",
                f"--dbname={scratch_db}",
                str(dump),
            ],
            env=env,
        )

        print("4. comparing")
        source_rev, restored_rev = revision(args.source_url), revision(db_url)
        if source_rev != restored_rev:
            failures.append(f"alembic revision {source_rev!r} != {restored_rev!r}")
        source_counts, restored_counts = counts(args.source_url), counts(db_url)
        missing = sorted(set(source_counts) - set(restored_counts))
        if missing:
            failures.append(f"tables missing after restore: {missing}")
        for table, expected in source_counts.items():
            got = restored_counts.get(table)
            if got != expected:
                failures.append(f"{table}: {expected} rows in source, {got} restored")
        print(f"   {len(source_counts)} tables, revision {restored_rev}")

        if failures:
            print("RESTORE CHECK FAILED", file=sys.stderr)
            for failure in failures:
                print(f"  - {failure}", file=sys.stderr)
            return 1
        print("restore check passed")
        return 0
    finally:
        if not args.keep:
            subprocess.run(
                ["dropdb", "--if-exists", "--force", *client_args(parsed), scratch_db],
                capture_output=True,
                text=True,
                env={**os.environ, "PGPASSWORD": parsed.password or ""},
            )
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
