"""Alembic environment: uses the application's settings and models."""
import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

# make `backend.app...` importable when Alembic is started from the command line
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from backend.app.core.config import settings  # noqa: E402
from backend.app.core.database import Base  # noqa: E402
from backend.app.core.migrations import autogenerate_filter, load_all_models  # noqa: E402

config = context.config
# Only configure logging for command-line runs. When the application runs migrations at start-up there is no
# ini file, and reconfiguring logging there would silence the application's own loggers.
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

load_all_models()  # import every module under backend/app/models so Base.metadata is complete
target_metadata = Base.metadata


def _database_url() -> str:
    # An explicit sqlalchemy.url (tests, one-off commands) wins; otherwise the application's DATABASE_URL.
    return config.get_main_option("sqlalchemy.url") or settings.DATABASE_URL


def _configure(**kwargs):
    context.configure(
        target_metadata=target_metadata,
        compare_type=True,
        include_object=autogenerate_filter,
        **kwargs,
    )


def run_migrations_offline() -> None:
    _configure(url=_database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        _configure(connection=connection, render_as_batch=connection.dialect.name == "sqlite")
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
