"""
Database migrations with Alembic (see docs/MIGRATIONS.md).

Adoption is deliberately gradual:
  * MIGRATE_ON_START is OFF by default, and does nothing until a baseline revision exists in backend/migrations/versions.
    While it is off (or no revision exists) the application keeps using create_all() + core/schema_upgrades.py.
  * When it is on, start-up brings the database to the latest revision. A database that was created before Alembic
    existed (tables present, no alembic_version) is adopted by stamping it at the baseline instead of re-creating anything.
"""
import importlib
import os
import pkgutil
from contextlib import contextmanager
from typing import Optional, Set

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from backend.app.core.config import settings
from backend.app.core.logging import logger
from backend.app.core.schema_upgrades import ensure_schema_upgrades

# backend/app/core/migrations.py -> backend/migrations
MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "migrations")
_ADVISORY_LOCK_KEY = 7340021  # arbitrary application-wide id for the PostgreSQL advisory lock
_APP_MARKER_TABLE = "users"   # present in every database that already holds EDWISE data


def load_all_models() -> None:
    """Import every module of backend.app.models so Base.metadata describes the complete schema."""
    import backend.app.models as models_package

    for module in pkgutil.iter_modules(models_package.__path__):
        importlib.import_module(f"{models_package.__name__}.{module.name}")


def managed_elsewhere_index_names() -> Set[str]:
    """Names of indexes created by core/schema_upgrades.py (not declared on the models)."""
    try:
        from backend.app.core import schema_upgrades

        return {entry[0] for entry in getattr(schema_upgrades, "_INDEXES", [])}
    except Exception:  # noqa: BLE001 - only used to reduce noise in `alembic check`
        return set()


def autogenerate_filter(obj, name, type_, reflected, compare_to) -> bool:
    """
    Shared by migrations/env.py and the tests: indexes created by the start-up helper are not declared on the models,
    so they must not be reported as unexpected by autogenerate / `alembic check` / the drift test.
    """
    if type_ == "index" and reflected and name in managed_elsewhere_index_names():
        return False
    return True


def make_config(url: Optional[str] = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", MIGRATIONS_DIR)
    if url:
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@contextmanager
def _migration_lock(engine: Engine):
    """One migrating process at a time (Render briefly runs the old and the new instance side by side)."""
    if engine.dialect.name != "postgresql":
        yield
        return
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _ADVISORY_LOCK_KEY})
        yield
    finally:
        try:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _ADVISORY_LOCK_KEY})
        finally:
            connection.close()


def run_migrations(engine: Engine) -> Optional[str]:
    """
    Bring the database behind `engine` to the latest revision. Returns a short status string for the log, or
    None when no migration files exist yet (the caller then keeps the legacy create_all() path).
    """
    cfg = make_config(engine.url.render_as_string(hide_password=False))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    if not heads:
        return None
    if len(heads) > 1:
        raise RuntimeError(f"Several migration heads exist ({', '.join(heads)}); merge them with `alembic merge`.")
    head = heads[0]
    baseline = script.get_bases()[0]

    with _migration_lock(engine):
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
            has_app_tables = _APP_MARKER_TABLE in set(inspect(connection).get_table_names())

        if current is None and has_app_tables:
            # Created by the pre-Alembic start-up code: make sure it has every column/index that code adds, then
            # record it as being at the baseline. Nothing is re-created and no data is touched.
            ensure_schema_upgrades(engine)
            command.stamp(cfg, baseline)
            current = baseline
            action = f"adopted the existing database at baseline {baseline}"
        elif current is not None and not has_app_tables:
            if settings.is_production:
                raise RuntimeError(
                    "alembic_version exists but the application tables are missing; refusing to recreate an empty "
                    "schema in production. Restore the database or investigate before restarting."
                )
            command.stamp(cfg, "base", purge=True)  # development/tests: tables were dropped, start over
            current = None
            action = "restarted from an emptied development database"
        else:
            action = ""

        if current == head:
            result = (action + "; " if action else "") + f"schema already at {head}"
        else:
            command.upgrade(cfg, "head")
            result = (action + "; " if action else "") + f"upgraded {current or 'empty database'} -> {head}"

    # Indexes are still created by the start-up helper (idempotent); move them into a migration when convenient.
    ensure_schema_upgrades(engine)
    logger.info(f"Database migrations: {result}")
    return result


def migrate_database(engine: Engine) -> Optional[str]:
    """
    Called by application start-up. None means "migrations are not in use" (flag off, or no revision files yet):
    the caller then falls back to Base.metadata.create_all() + ensure_schema_upgrades().
    """
    flag = getattr(settings, "MIGRATE_ON_START", None)
    if flag is None:
        flag = os.environ.get("MIGRATE_ON_START", "").strip().lower() in ("1", "true", "yes")
    if not flag:
        return None
    return run_migrations(engine)
