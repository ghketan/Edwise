"""
Database migrations with Alembic (see docs/MIGRATIONS.md).

Adoption is deliberately gradual:
School deployments require a reviewed revision. Only verified legacy schemas may be adopted.
"""
import importlib
import os
import pkgutil
from contextlib import contextmanager
from typing import Optional, Set

from alembic import command
from alembic.autogenerate import compare_metadata
from backend.app.core.database import Base
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from backend.app.core.config import settings
from backend.app.core.logging import logger
from backend.app.core.schema_upgrades import ensure_indexes
from backend.app.models.user import UserRole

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
    if type_ == "table" and name == "rate_limit_events":
        return False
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


def schema_differences(engine):
    load_all_models()
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={
            "include_object": autogenerate_filter, "compare_type": True,
        })
        differences = compare_metadata(context, Base.metadata)
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())
        if engine.dialect.name == "postgresql" and "users" in tables:
            labels = next((item["labels"] for item in inspector.get_enums() if item["name"] == "userrole"), [])
            expected = {role.value for role in UserRole}
            if set(labels) == expected - {UserRole.COORDINATOR.value}:
                differences.append(("missing_coordinator_enum_label",))
            elif set(labels) != expected:
                differences.append(("unexpected_userrole_enum_labels", labels))
        for name, table in Base.metadata.tables.items():
            if name not in tables:
                continue
            if inspector.get_pk_constraint(name)["constrained_columns"] != list(table.primary_key.columns.keys()):
                differences.append(("primary_key", name))
            checks = {c["name"] for c in inspector.get_check_constraints(name)}
            for constraint in table.constraints:
                if constraint.__class__.__name__ == "CheckConstraint" and constraint.name not in checks:
                    differences.append(("missing_check", name, constraint.name))
    return differences


def _adoption_revision(engine, head):
    # Recognize reviewed layouts by their complete differences from current metadata.
    differences = schema_differences(engine)
    if not differences:
        return head
    if head == "0004":
        if not any(change[0] == "add_table" and change[1].name == "coordinator_assignments" for change in differences):
            raise RuntimeError("Legacy schema differs from reviewed revisions. Stop and reconcile before stamping.")
        differences = [change for change in differences if not (
            change[0] == "add_table" and change[1].name == "coordinator_assignments"
            or change[0] == "add_index" and change[1].table.name == "coordinator_assignments"
            or change[0] == "missing_coordinator_enum_label"
        )]
        if not differences:
            return "0003"
        head = "0003"
    if head == "0003":
        feature_tables = {"school_import_profiles", "school_import_runs", "support_cases"}
        added_tables = {change[1].name for change in differences if change[0] == "add_table"}
        if added_tables == feature_tables:
            differences = [change for change in differences if not (
                change[0] == "add_table" and change[1].name in feature_tables
                or change[0] == "add_index" and change[1].table.name in feature_tables
            )]
            if not differences:
                return "0002"
            head = "0002"
    additions = {("users", "mfa_secret"), ("users", "mfa_counter"),
                 ("attendance_records", "version"), ("marks", "version")}
    if head == "0002" and len(differences) == len(additions) and all(
        d[0] == "add_column" for d in differences
    ) and {(d[2], d[3].name) for d in differences} == additions:
        return "0001"
    raise RuntimeError("Legacy schema differs from reviewed revisions. Stop and reconcile before stamping.")


def run_migrations(engine: Engine) -> str:
    """
    Upgrade a verified schema and return the outcome. Missing revisions stop startup.
    """
    cfg = make_config(engine.url.render_as_string(hide_password=False))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    if not heads:
        raise RuntimeError("Missing database revision")
    if len(heads) > 1:
        raise RuntimeError(f"Several migration heads exist ({', '.join(heads)}); merge them with `alembic merge`.")
    head = heads[0]

    with _migration_lock(engine):
        with engine.connect() as connection:
            current = MigrationContext.configure(connection).get_current_revision()
            tables = set(inspect(connection).get_table_names()) - {"alembic_version", "rate_limit_events"}
            has_app_tables = _APP_MARKER_TABLE in tables
            if tables and not has_app_tables:
                raise RuntimeError("Unexpected partial database. Refusing to create tables.")

        if current is None and has_app_tables:
            baseline = _adoption_revision(engine, head)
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

        if schema_differences(engine):
            raise RuntimeError("Database schema does not match current application models")
        ensure_indexes(engine)
    logger.info(f"Database migrations: {result}")
    return result


def migrate_database(engine: Engine) -> Optional[str]:
    """
    School startup always migrates. Development and demo can opt into migrations.
    """
    flag = getattr(settings, "MIGRATE_ON_START", None)
    if flag is None:
        flag = os.environ.get("MIGRATE_ON_START", "").strip().lower() in ("1", "true", "yes")
    if not flag and not settings.school_mode:
        return None
    return run_migrations(engine)
