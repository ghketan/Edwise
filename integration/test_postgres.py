"""Run against a CI PostgreSQL service. Only the random schema created here is removed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import secrets
import subprocess
import sys
from pathlib import Path
from threading import Barrier
from time import perf_counter
from uuid import uuid4

from alembic import command
from cryptography.fernet import Fernet
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from starlette.requests import Request
from backend.app.api.v1.users import update_user
from backend.app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError
from backend.app.schemas.user import UserUpdate
from backend.scripts.maintenance import cleanup
from backend.app.core.migrations import make_config, run_migrations
from backend.app.core.rate_limit import DatabaseRateLimitStore, RateLimitExceeded
from backend.app.core.file_store import save_file, delete_db_file, read_file
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.audit import AuditLog
from backend.app.models.institution import AcademicSession, Class, Student, Enrollment, Subject
from backend.app.models.user import User, UserRole
from backend.app.schemas.academics import AttendanceBulkSave, MarksBulkSave
from backend.app.services.academics_service import save_attendance, save_marks, import_marks_csv
from backend.app.services.report_service import generate_class_report_excel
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
            assert db.get(User, 1).username == "fixture"
            assert db.scalar(text("SELECT CAST('COORDINATOR' AS userrole)")) == UserRole.COORDINATOR.value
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


def race(engine, *functions, errors=(ConflictError,)):
    barrier = Barrier(len(functions), timeout=10)

    def worker(fn):
        with Session(engine) as db:
            barrier.wait()
            try:
                fn(db)
                return "saved"
            except errors:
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
        row = db.query(Mark).filter_by(exam_id=1).one()
        assert row.score in (60, 70) and row.version == 2
        assert db.query(AuditLog).filter_by(entity_name="mark", entity_id=row.id).count() == 2


def test_refresh_rotation_and_shared_limits(pg):
    with Session(pg) as db:
        token = create_user_tokens(db, db.get(User, 1)).refresh_token
    refresh = lambda db: refresh_user_token(db, token)
    race(pg, refresh, refresh, errors=(UnauthorizedError,))
    stores = [DatabaseRateLimitStore(pg), DatabaseRateLimitStore(pg)]
    race(pg, *(lambda db, store=s: store.check_and_hit("login", "one", 1, 60) for s in stores),
         errors=(RateLimitExceeded,))


def test_blob_replacement_rolls_back(pg):
    with Session(pg) as db:
        save_file(db, "submission", "first.pdf", b"first")
        db.commit()
        delete_db_file(db, "submission", "first.pdf")
        save_file(db, "submission", "second.pdf", b"second")
        db.rollback()
        assert read_file(db, "submission", "first.pdf")[0] == b"first"
        assert read_file(db, "submission", "second.pdf") is None

def test_parallel_attendance_edits(pg):
    def write(status, version):
        return lambda db: save_attendance(db, AttendanceBulkSave(
            session_id=1, class_id=1, subject_id=1, date=date.today(),
            entries=[{"student_id": 1, "status": status, "expected_versions": {1: version}}],
            reason="Class register correction"), user_id=1)

    race(pg, write("present", 0), write("absent", 0))
    race(pg, write("late", 1), write("excused", 1))
    with Session(pg) as db:
        row = db.query(AttendanceRecord).filter_by(date=date.today()).one()
        assert row.status in ("late", "excused") and row.version == 2


def test_mixed_school_workload(pg):
    """Small concurrent correctness smoke. Size staging to the actual school's load."""
    with Session(pg) as db:
        exams = [Exam(name=f"Import {i}", class_id=1, session_id=1, subject_id=1,
                      max_marks=100, date=date.today()) for i in range(4)]
        db.add_all(exams)
        db.flush()
        exam_ids = [e.id for e in exams]
        db.commit()

    def run(index):
        start = perf_counter()
        with Session(pg) as db:
            if index % 4 == 0:
                import_marks_csv(db, "Admission Number,Score,Version\nTEST,87,0\n",
                                 1, user_id=1, default_exam_id=exam_ids[index // 4],
                                 reason="Class import")
            elif index % 4 == 1:
                assert generate_class_report_excel(db, 1, 1).getvalue().startswith(b"PK")
            else:
                assert save_attendance(db, AttendanceBulkSave(
                    session_id=1, class_id=1, subject_id=1, date=date.today() - timedelta(days=index),
                    entries=[{"student_id": 1, "status": "present", "expected_versions": {}}],
                    reason="Class register"), user_id=1) == 1
        return perf_counter() - start

    with ThreadPoolExecutor(max_workers=6) as pool:
        durations = sorted(pool.map(run, range(16)))
    print(f"16 operations, 6 workers, max {durations[-1]:.3f}s")
    with Session(pg) as db:
        assert db.query(Mark).filter(Mark.exam_id.in_(exam_ids), Mark.score == 87).count() == 4
        assert db.query(AttendanceRecord).filter(AttendanceRecord.date < date.today()).count() == 8


def test_school_startup(pg):
    # Settings, route registration and the database engine are process-wide.
    env = dict(os.environ, DATABASE_URL=pg.url.render_as_string(hide_password=False),
               ENVIRONMENT="production", DEMO_MODE="false", FILE_STORAGE="db",
               SECRET_KEY=secrets.token_urlsafe(48), METRICS_TOKEN=secrets.token_urlsafe(48),
               MFA_ENCRYPTION_KEY=Fernet.generate_key().decode(), SCHOOL_NAME="Synthetic School",
               PRIVACY_CONTACT="office@example.invalid", PRIVACY_NOTICE_URL="https://school.invalid/privacy",
               ALLOWED_ORIGINS="https://school.invalid", SCHOOL_TIMEZONE="Asia/Kolkata",
               RATE_LIMIT_BACKEND="database", TRUSTED_PROXY_HOPS="1")
    script = '''
import os
from fastapi.testclient import TestClient
from backend.app.main import app
with TestClient(app) as client:
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    assert "Synthetic School" in client.get("/api/v1/legal/privacy").text
    assert client.get("/api/v1/ml/models").status_code == 404
    assert client.get("/metrics").status_code == 404
    assert client.get("/metrics", headers={"authorization": "Bearer " + os.environ["METRICS_TOKEN"]}).status_code == 200
    for origin in ("https://school.invalid", "https://demo.invalid"):
        r = client.get("/health", headers={"origin": origin})
        assert r.headers.get("access-control-allow-origin") == (origin if origin == "https://school.invalid" else None)
'''
    subprocess.run([sys.executable, "-c", script], env=env, check=True, timeout=60,
                   cwd=Path(__file__).resolve().parents[1])

def test_rate_limit_retention(pg):
    DatabaseRateLimitStore(pg)
    with Session(pg) as db:
        db.execute(text("INSERT INTO rate_limit_events(namespace,bucket_key,ts) "
                        "VALUES ('qa','expired',0), ('qa','recent',extract(epoch from now()))"))
        db.commit()
        assert cleanup(db)["old_limit_events"] == 1
        assert cleanup(db, apply=True)["old_limit_events"] == 1
        assert db.scalars(text("SELECT bucket_key FROM rate_limit_events WHERE namespace='qa'")).all() == ["recent"]


def test_admins_cannot_suspend_each_other_concurrently(pg):
    with Session(pg) as db:
        second = User(username="second", hashed_password="unused", role=UserRole.ADMINISTRATOR,
                      is_active=True, is_verified=True)
        db.add(second)
        db.commit()
        second_id = second.id

    def suspend(acting, target, change):
        def action(db):
            req = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 8080)})
            update_user(target, change, req, db=db, admin=db.get(User, acting))
        return action

    race(pg, suspend(1, second_id, UserUpdate(is_verified=False)),
         suspend(second_id, 1, UserUpdate(is_active=False)), errors=(ForbiddenError,))
    with Session(pg) as db:
        assert db.query(User).filter_by(role=UserRole.ADMINISTRATOR, is_active=True, is_verified=True).count() == 1
        assert db.query(AuditLog).filter_by(action="user.updated").count() == 1
