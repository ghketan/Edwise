"""Run against a CI PostgreSQL service. Only the random schema created here is removed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
from threading import Barrier
from uuid import uuid4

from alembic import command
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.app.core.exceptions import ConflictError, UnauthorizedError
from backend.app.core.migrations import make_config, run_migrations
from backend.app.core.rate_limit import DatabaseRateLimitStore, RateLimitExceeded
from backend.app.core.file_store import save_file, delete_db_file, read_file
from backend.app.models.academics import Exam, Mark
from backend.app.models.audit import AuditLog
from backend.app.models.institution import AcademicSession, Class, Student, Enrollment, Subject
from backend.app.models.user import User, UserRole
from backend.app.schemas.academics import MarksBulkSave
from backend.app.services.academics_service import save_marks, import_marks_csv
from backend.app.services.auth_service import create_user_tokens, refresh_user_token


@pytest.fixture(scope="module")
def pg():
    url = make_url(os.environ["TEST_POSTGRES_URL"])
    assert url.get_backend_name() == "postgresql"
    schema = "edwise_test_" + uuid4().hex
    control = create_engine(url)
    with control.begin() as c:
        c.execute(CreateSchema(schema))
    isolated = url.update_query_dict({"options": "-csearch_path=" + schema})
    engine = create_engine(isolated)
    try:
        with engine.connect() as c:
            assert c.scalar(text("select current_schema()")) == schema
        cfg = make_config(isolated.render_as_string(hide_password=False))
        command.upgrade(cfg, "0001")
        with engine.begin() as c:
            c.execute(text("INSERT INTO users(username,hashed_password,role,is_active,is_verified) "
                           "VALUES ('fixture','unused','ADMINISTRATOR',true,true)"))
            c.execute(text("DROP TABLE alembic_version"))
        assert "adopted" in run_migrations(engine)
        assert "already at" in run_migrations(engine)
        with Session(engine) as db:
            assert db.query(User).one().username == "fixture"
            today = date.today()
            db.add(AcademicSession(name="School", start_date=today, end_date=today + timedelta(days=90),
                                   is_active=True))
            db.add(Subject(name="Math", code="M"))
            db.flush()
            db.add(Class(name="One", session_id=1))
            db.flush()
            db.add(Student(admission_number="TEST", full_name="Example", class_id=1))
            db.add(Exam(name="Quiz", class_id=1, session_id=1, subject_id=1, max_marks=100, date=today))
            db.flush()
            db.add(Enrollment(student_id=1, session_id=1, class_id=1))
            db.commit()
        yield engine
    finally:
        engine.dispose()
        with control.begin() as c:
            c.execute(DropSchema(schema, cascade=True))
        control.dispose()


def race(engine, *functions):
    barrier = Barrier(len(functions), timeout=10)

    def worker(fn):
        with Session(engine) as db:
            barrier.wait()
            try:
                fn(db)
                return "saved"
            except (ConflictError, UnauthorizedError, RateLimitExceeded):
                return "conflict"

    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        assert sorted(pool.map(worker, functions)) == ["conflict", "saved"]


def test_same_version_only_one_writer(pg):
    def write(score, version):
        return lambda db: save_marks(db, MarksBulkSave(exam_id=1, reason="Teacher reviewed",
            entries=[{"student_id": 1, "score": score, "expected_version": version}]), user_id=1)
    race(pg, write(40, 0), write(50, 0))
    race(pg, write(60, 1), lambda db: import_marks_csv(db,
         "Admission Number,Score,Version\nTEST,70,1\n", 1, user_id=1, default_exam_id=1,
         reason="Teacher import"))
    with Session(pg) as db:
        row = db.query(Mark).one()
        assert row.score in (60, 70) and row.version == 2
        assert db.query(AuditLog).filter_by(entity_name="mark").count() == 2


def test_refresh_rotation_and_shared_limits(pg):
    with Session(pg) as db:
        token = create_user_tokens(db, db.query(User).one()).refresh_token
    refresh = lambda db: refresh_user_token(db, token)
    race(pg, refresh, refresh)
    stores = [DatabaseRateLimitStore(pg), DatabaseRateLimitStore(pg)]
    race(pg, *(lambda db, store=s: store.check_and_hit("login", "one", 1, 60) for s in stores))


def test_blob_replacement_rolls_back(pg):
    with Session(pg) as db:
        save_file(db, "submission", "first.pdf", b"first")
        db.commit()
        delete_db_file(db, "submission", "first.pdf")
        save_file(db, "submission", "second.pdf", b"second")
        db.rollback()
        assert read_file(db, "submission", "first.pdf")[0] == b"first"
        assert read_file(db, "submission", "second.pdf") is None
