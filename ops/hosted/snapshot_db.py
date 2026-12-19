"""Record table counts and checksums for comparing a synthetic staging restore."""

import argparse
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path

import psycopg2
from psycopg2 import sql


TABLES = (
    "users", "students", "classes", "enrollments", "exams", "marks",
    "attendance_records", "audit_log", "stored_files",
)


def snapshot(conn):
    conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
    with conn.cursor() as cur:
        cur.execute("SET LOCAL timezone TO 'UTC'")
        cur.execute("SELECT version_num FROM alembic_version")
        result = {"revision": cur.fetchone()[0], "tables": {}}
        for name in TABLES:
            cur.execute(sql.SQL(
                'SELECT row_json FROM (SELECT to_jsonb(t)::text AS row_json FROM {} AS t) AS snapshot_rows '
                'ORDER BY row_json COLLATE "C"'
            ).format(sql.Identifier(name)))
            digest = hashlib.sha256()
            count = 0
            for (row,) in cur:
                digest.update(row.encode("utf-8"))
                digest.update(b"\n")
                count += 1
            result["tables"][name] = {"rows": count, "sha256": digest.hexdigest()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="Baseline snapshot taken before restoring")
    args = parser.parse_args()
    if not os.environ.get("PGDATABASE") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("Select the staging or recovery database explicitly and use PGSSLMODE=verify-full.")
    try:
        with closing(psycopg2.connect(connect_timeout=10)) as conn:
            result = snapshot(conn)
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
        if args.compare is not None:
            baseline = json.loads(args.compare.read_text(encoding="utf-8-sig"))
            if baseline != result:
                parser.exit(1, "Source and restored snapshots differ. Review the two evidence files.\n")
            print("Matched migration revision, row counts, and checksums on all nine tables.")
    except (psycopg2.Error, OSError, ValueError) as exc:
        parser.exit(1, f"Staging database snapshot failed: {exc}\n")


if __name__ == "__main__":
    main()
