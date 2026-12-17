# PostgreSQL migrations

School mode runs Alembic on startup. The only revision directory is [backend/migrations/versions](../backend/migrations/versions). The current chain starts with 0001 (the previous application schema) and adds 0002 (attendance and mark versions, encrypted staff factors and replay counters). Both migrations are required. The application takes a PostgreSQL advisory lock during startup and uses a second connection for migration work. Use a direct connection or session pooling during upgrades.

## Rehearse first

1. Take a protected backup and restore it into a separate PostgreSQL 16 database. For a new school start with an empty database. Configure DATABASE_URL for that disposable database. Review the database name and server with the operator. Keep credentials out of command lines and logs.
2. From the repository root, with the release Python environment activated, run the same entry point as application startup.

    ```sh
    python -c "from backend.app.core.database import engine; from backend.app.core.migrations import run_migrations; print(run_migrations(engine))"
    python -m alembic -c backend/alembic.ini current
    python -m alembic -c backend/alembic.ini heads
    python -m alembic -c backend/alembic.ini check
    ```

3. Repeat the first command. Require a single current revision matching head, no pending model changes and unchanged synthetic records. Check login, exports, attendance, grade corrections and file access. See [integration tests](../integration/test_postgres.py) for isolated adoption, concurrency and school startup checks.
4. For an approved upgrade drain traffic, suspend writes and jobs, take a fresh backup, then run the rehearsed migration once. Bring up one new instance. Verify /ready, role checks and sample records before reopening traffic.

## Schema decisions

- Empty database. Apply the full revision chain.
- Unversioned application. The startup helper compares mapped metadata, primary keys and named checks. At head 0002 it recognizes the 0001 layout by exactly four missing columns. It stamps 0001 and upgrades. A matching current layout can be adopted at head. Operator-managed rate limit events and known auxiliary indexes are excluded from Alembic comparison.
- Versioned database. Upgrade from the recorded revision, check model differences and ensure auxiliary indexes. Missing or multiple heads, incomplete layouts and unexpected drift stop migration. A drift check does not prove that existing data, custom triggers, grants or check expressions are correct. Review those separately.
- Never run a blanket stamp, drop a table or patch the revision history to bypass a failure. Reproduce the drift on a copy. Review and test an explicit repair before retrying. Development and demo retain the legacy startup path unless MIGRATE_ON_START=true. This flag cannot disable school migrations.

## Rollback and future changes

Keep writes paused after a failed migration. Compare the old binary's schema and authentication requirements on a clone before rolling the image back. An older version may ignore MFA and row versions. Keep that version isolated. Prefer a reviewed forward fix, or restore the prior backup to a new database, reconcile subsequent writes and verify the previous release there before traffic moves. Downgrading 0002 deletes enrollment keys and version history.

Generate future revisions only against a disposable database at the current head. Review the generated SQL, backfill plan, constraints, indexes and downgrade effects. Add explicit adoption rules when supporting another unversioned layout. Require both an empty install and a seeded upgrade in CI.
