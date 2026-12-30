"""
Validate the committed migration chain and adoption of unversioned data.
Run:  python -m pytest tests/test_migrations.py -q   (needs alembic and the backend requirements installed)
"""
import os

os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_edwise.db")
os.environ.setdefault("SECRET_KEY", "test-only-" + "m" * 48)
os.environ.setdefault("DEMO_MODE", "false")

import pytest  # noqa: E402
from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import create_engine, inspect  # noqa: E402

from backend.app.core.database import Base  # noqa: E402
from backend.app.core.migrations import autogenerate_filter, load_all_models, make_config, run_migrations  # noqa: E402


@pytest.fixture(autouse=True)
def _needs_baseline():
    if not ScriptDirectory.from_config(make_config()).get_heads():
        pytest.fail("missing migration baseline")


def _current_revision(engine):
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def test_migrations_build_the_schema_the_models_describe(tmp_path):
    load_all_models()
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    status = run_migrations(engine)
    assert status and "upgraded" in status
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"include_object": autogenerate_filter})
        differences = compare_metadata(context, Base.metadata)
    assert differences == [], f"models and migrations disagree - create a migration: {differences}"
    engine.dispose()


def test_a_database_created_before_alembic_is_adopted_in_place(tmp_path):
    load_all_models()
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    Base.metadata.create_all(engine)  # what the old start-up did
    tables_before = set(inspect(engine).get_table_names())

    status = run_migrations(engine)
    head = ScriptDirectory.from_config(make_config()).get_heads()[0]
    assert status and "adopted" in status
    assert _current_revision(engine) == head
    assert tables_before <= set(inspect(engine).get_table_names())
    engine.dispose()


def test_running_twice_is_harmless(tmp_path):
    load_all_models()
    engine = create_engine(f"sqlite:///{tmp_path / 'twice.db'}")
    run_migrations(engine)
    second = run_migrations(engine)
    assert second and "already at" in second
    engine.dispose()

def test_never_stamp_an_incomplete_database(tmp_path):
    load_all_models()
    engine = create_engine(f"sqlite:///{tmp_path / 'incomplete.db'}")
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if t.name != "refresh_sessions"])
    with pytest.raises(RuntimeError, match="Legacy schema"):
        run_migrations(engine)
    assert _current_revision(engine) is None
    engine.dispose()


@pytest.mark.parametrize("revision", ["0001", "0002", "0003"])
def test_previous_schema_preserves_existing_data(tmp_path, revision):
    from alembic import command
    from sqlalchemy import text
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    command.upgrade(make_config(str(engine.url)), revision)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users(username,hashed_password,role,is_active,is_verified) "
                          "VALUES ('fixture','unused','TEACHER',true,true)"))
        conn.execute(text("DROP TABLE alembic_version"))
    run_migrations(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT username, mfa_secret FROM users")).one() == ("fixture", None)
    engine.dispose()
