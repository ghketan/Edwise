"""PostgreSQL backup and isolated recovery rehearsal using libpq service environment variables.

PGDATABASE, PGHOST, PGUSER, PGPASSFILE and PGSSLMODE come from the operator.
The backup directory must be an encrypted, access-controlled off-host volume.
"""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import time

import psycopg2


def backup(folder):
    if not folder.is_dir() or not os.environ.get("PGDATABASE"):
        raise ValueError("Provide an existing backup directory and set PGDATABASE")
    name = datetime.now(timezone.utc).strftime("edwise-%Y%m%dT%H%M%S%fZ.dump")
    archive = folder / name
    partial = folder / (name + ".partial")
    with partial.open("xb") as out:
        os.chmod(partial, 0o600)
        subprocess.run(["pg_dump", "--no-password", "--format=custom", "--no-owner",
                        "--no-privileges"], stdout=out, check=True)
    subprocess.run(["pg_restore", "--list", str(partial)], check=True, stdout=subprocess.DEVNULL)
    partial.rename(archive)
    metric = folder / "edwise_backup.prom"
    tmp = metric.with_suffix(".tmp")
    tmp.write_text(f"edwise_last_backup_unixtime {int(time.time())}\n", encoding="ascii")
    tmp.replace(metric)
    print(archive)


def restore(archive, target):
    if not target.startswith("edwise_restore_") or not target.replace("_", "").isalnum():
        raise ValueError("Expected an empty, isolated database named edwise_restore_...")
    if target == os.getenv("PGDATABASE"):
        raise ValueError("Restore target must differ from backup source")
    started = time.monotonic()
    with psycopg2.connect(dbname=target) as db, db.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema') LIMIT 1")
        if cursor.fetchone():
            raise RuntimeError("Refusing to restore over existing data")
    subprocess.run(["pg_restore", "--exit-on-error", "--single-transaction", "--no-owner",
                    "--no-privileges", "--no-password", "--dbname", target, str(archive)], check=True)
    with psycopg2.connect(dbname=target) as db, db.cursor() as cursor:
        cursor.execute("""SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM marks),
                           (SELECT count(*) FROM attendance_records), (SELECT count(*) FROM audit_log),
                           (SELECT count(*) FROM stored_files),
                           (SELECT count(*) FROM stored_files WHERE size <> octet_length(data))""")
        counts = cursor.fetchone()
        if counts[-1]:
            raise RuntimeError("Stored file size mismatch")
        print("users, marks, attendance, audit, files", counts[:-1])
    print(f"Restored and checked in {time.monotonic() - started:.2f}s")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("path", type=Path)
    cli.add_argument("--restore-into")
    args = cli.parse_args()
    if args.restore_into:
        restore(args.path, args.restore_into)
    else:
        backup(args.path)
