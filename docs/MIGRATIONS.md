# Database migrations with Alembic

**Status: prepared but UNTESTED** (Alembic could not be run where this was written). Nothing changes in production until you
generate a baseline, review it, and switch `MIGRATE_ON_START` on. Every step below has a check that tells you whether to continue.

## Why
Today start-up runs `create_all()` plus `core/schema_upgrades.py`, which can add missing columns/indexes but cannot rename, drop,
retype or backfill anything. Alembic gives every schema change a reviewed, versioned, repeatable file, and the drift test fails
CI if someone edits a model without writing the migration.

## How adoption works (so you know what the switch does)
- New files only; the flag `MIGRATE_ON_START` defaults to **off** -> start-up keeps using `create_all()` + the upgrader, exactly as now.
- Flag **on** and a baseline exists:
  - empty database -> `alembic upgrade head` builds everything;
  - **existing database with tables but no `alembic_version` (your Neon database)** -> the old upgrader runs once, then the
    database is **stamped** at the baseline. Nothing is re-created, no row is touched;
  - already versioned -> only newer revisions are applied.
- A PostgreSQL advisory lock keeps two instances (Render briefly runs old + new) from migrating at once.
- If a migration fails, start-up raises, the new deploy is marked failed and Render keeps the old instance serving.

## Step 1 - install and add the files
1. Apply the patch / unzip over the repo (new files only).
2. Add the dependency you tested with to `backend/requirements.txt` (check with `pip freeze | findstr /i alembic`), e.g.
   `alembic==1.20.1`, then `pip install -r backend/requirements.txt`.
3. `config.py` (one line, inside `class Settings`): `MIGRATE_ON_START: bool = False`

## Step 2 - generate the baseline on a SCRATCH PostgreSQL (not Neon production)
Use PostgreSQL, not SQLite, so the baseline carries PostgreSQL types and defaults.
```
docker run --rm -d --name pg-baseline -e POSTGRES_PASSWORD=pw -p 55432:5432 postgres:16-alpine
# PowerShell:  $env:DATABASE_URL = "postgresql+psycopg2://postgres:pw@localhost:55432/postgres"
# bash:        export DATABASE_URL=postgresql+psycopg2://postgres:pw@localhost:55432/postgres
alembic -c backend/alembic.ini revision --autogenerate --rev-id 0001 -m "baseline"
```
Expected: one new file `backend/migrations/versions/0001_baseline.py` creating every table (about 20) and the enum type.

**Send me that file before going further** (and `pip freeze | findstr /i "sqlalchemy alembic"`). I will review it for: missing tables,
enum/JSON/boolean defaults, `token_version` / `must_change_password` / `claim_code_hash` columns, FK `ondelete` rules, and anything it would drop.

## Step 3 - prove the baseline equals the models
```
alembic -c backend/alembic.ini upgrade head      # builds the scratch database from the baseline
alembic -c backend/alembic.ini check             # must print "No new upgrade operations detected."
python -m pytest tests/test_migrations.py -q     # 3 tests, no longer skipped
```
Do not continue if `check` lists operations: either a model changed or the baseline is wrong.

## Step 4 - rehearse on a copy of production (Neon branch)
In the Neon console create a **branch** of the production database (free, copy-on-write). Point `DATABASE_URL` at the **branch** and run:
```
alembic -c backend/alembic.ini stamp head        # what adoption does
alembic -c backend/alembic.ini check             # compares the REAL schema with the models
```
`check` must be clean. Differences here are exactly what adoption would paper over; send them to me. Delete the branch afterwards.

## Step 5 - wire the application (manual edits; your files have changed since my copies)
`backend/app/main.py`, in `lifespan`, replace the two lines
```python
    Base.metadata.create_all(bind=engine)
    ensure_schema_upgrades(engine)
```
with
```python
    if migrate_database(engine) is None:     # migrations not in use (flag off / no baseline): legacy path
        Base.metadata.create_all(bind=engine)
        ensure_schema_upgrades(engine)
```
and add `from backend.app.core.migrations import migrate_database`.
Do the same replacement in `backend/seed_data.py` and `backend/scripts/create_admin.py` (they also call `create_all`). This matters:
a fresh database created by `create_all()` from newer models would later be stamped at the OLD baseline and a future migration
would fail with "column already exists".

Tests: the fixtures call `Base.metadata.drop_all(engine)` which leaves `alembic_version` behind. The runner copes with that outside
production (it re-stamps and rebuilds), but if you ever see "table missing" in a test run, delete `test_edwise.db` first.

## Step 6 - roll out
1. Deploy with the flag **off** (default). Nothing changes. Check the startup log is clean.
2. Set `MIGRATE_ON_START=true` on Render and redeploy. Expected log line:
   `Database migrations: adopted the existing database at baseline 0001; schema already at 0001`
3. Run `scripts/smoke_test.py` and the checklist as usual. Keep the flag on from now on.
4. Neon note: advisory locks need a **direct** connection. If `DATABASE_URL` is the pooled endpoint (host contains `-pooler`),
   the lock may not be exclusive; harmless in practice (a concurrent run fails and the deploy is retried), but a direct URL is better.

## Everyday workflow
1. Change a model.
2. `alembic -c backend/alembic.ini revision --autogenerate -m "add xyz"` (against your local database at head).
3. **Read the generated file.** Autogenerate misses renames (it sees drop + add), data backfills and some constraint changes.
4. Commit model + migration together. CI's `tests/test_migrations.py` fails if they disagree.
5. Deploy: start-up applies it under the lock.
Prefer additive, backwards-compatible steps (add a nullable column -> deploy code -> backfill -> tighten), because the old
instance keeps serving during a Render deploy. Roll back with a new forward migration; `alembic downgrade -1` is only a
local/last-resort tool. Take a Neon restore point (or branch) before any destructive migration.

## Known gaps
- The helper indexes in `core/schema_upgrades.py` are still created by that helper after migrating (idempotent). Move them into a
  migration when convenient; `autogenerate_filter` keeps them out of `alembic check` meanwhile.
- `compare_type=True` can raise false positives for PostgreSQL enums/JSON. If `check` complains only about types that already match,
  set `compare_type=False` in `migrations/env.py` and say so in the commit message.
