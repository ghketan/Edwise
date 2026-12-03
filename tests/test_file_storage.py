"""
End-to-end tests for uploaded-file storage (FILE_STORAGE=db): upload, authorised download, replacement, limits.
Run:  python -m pytest tests/test_file_storage.py -q
(Written against the patched code; could not be executed where the patch was prepared.)
"""
import datetime
import os

os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///./test_edwise.db"
os.environ["SECRET_KEY"] = "test-only-" + "f" * 48
os.environ["DEMO_MODE"] = "false"
os.environ["FILE_STORAGE"] = "db"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.core.database import Base, SessionLocal, engine  # noqa: E402
from backend.app.core.rate_limit import reset_all_limiters  # noqa: E402
from backend.app.core.security import get_password_hash  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models.academics import Assignment  # noqa: E402
from backend.app.models.files import StoredFile  # noqa: E402
from backend.app.models.institution import (  # noqa: E402
    AcademicSession, Class, ClassSubjectTeacher, Enrollment, Student, Subject, Teacher,
)
from backend.app.models.user import User, UserRole  # noqa: E402

V1 = "/api/v1"
PW = "Sup3r-secret-pw"
ids = {}
PDF = b"%PDF-1.4\n%fake but valid-looking header\n" + b"x" * 200


def _user(db, name, role):
    u = User(username=name, hashed_password=get_password_hash(PW), role=role, is_active=True, is_verified=True)
    db.add(u)
    db.flush()
    return u


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        db = SessionLocal()
        today = datetime.date.today()
        sess = AcademicSession(name="FS-ACTIVE", start_date=today, end_date=today + datetime.timedelta(days=200), is_active=True)
        db.add(sess)
        db.flush()
        cls = Class(name="Grade 6", session_id=sess.id)
        subj = Subject(name="Art", code="ART")
        db.add_all([cls, subj])
        db.flush()
        t_in = Teacher(employee_id="FS_T_IN", full_name="In scope", user_id=_user(db, "FS_T_IN", UserRole.TEACHER).id)
        t_out = Teacher(employee_id="FS_T_OUT", full_name="Out of scope", user_id=_user(db, "FS_T_OUT", UserRole.TEACHER).id)
        db.add_all([t_in, t_out])
        db.flush()
        db.add(ClassSubjectTeacher(session_id=sess.id, class_id=cls.id, section_id=None, subject_id=subj.id, teacher_id=t_in.id))
        for adm in ("FS_S1", "FS_S2"):
            u = _user(db, adm, UserRole.STUDENT)
            st = Student(admission_number=adm, full_name=adm, class_id=cls.id, user_id=u.id, is_roster_claimed=True)
            db.add(st)
            db.flush()
            db.add(Enrollment(student_id=st.id, session_id=sess.id, class_id=cls.id, status="active"))
        asg = Assignment(session_id=sess.id, class_id=cls.id, subject_id=subj.id, title="Sketch",
                         max_points=10.0, due_date=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3))
        db.add(asg)
        db.commit()
        ids["assignment"] = asg.id
        db.close()
        yield c
    engine.dispose()
    try:
        os.remove("test_edwise.db")
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _fresh_limits():
    reset_all_limiters()


def auth(client, name):
    r = client.post(f"{V1}/auth/login", json={"username": name, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def upload(client, who, name="hw.pdf", data=PDF):
    return client.post(f"{V1}/assignments/{ids['assignment']}/submit-file", headers=auth(client, who),
                       files={"file": (name, data, "application/pdf")}, data={"content": "my work"})


def stored_count():
    db = SessionLocal()
    try:
        return db.query(StoredFile).count()
    finally:
        db.close()


def test_upload_is_stored_in_the_database_and_downloadable_by_the_owner(client):
    r = upload(client, "FS_S1")
    assert r.status_code == 200, r.text
    url = r.json()["attachment_url"]
    assert url.startswith(f"{V1}/assignments/files/")
    assert stored_count() == 1

    got = client.get(url, headers=auth(client, "FS_S1"))
    assert got.status_code == 200 and got.content == PDF
    assert "attachment" in got.headers["content-disposition"] and "hw.pdf" in got.headers["content-disposition"]
    assert got.headers["content-type"].startswith("application/pdf")


def test_only_the_owner_and_the_subject_teacher_can_download(client):
    url = client.get(f"{V1}/assignments/{ids['assignment']}/submissions", headers=auth(client, "FS_T_IN")).json()[0]["attachment_url"]
    assert client.get(url, headers=auth(client, "FS_T_IN")).status_code == 200      # teacher of the subject
    assert client.get(url, headers=auth(client, "FS_S2")).status_code == 403        # another student
    assert client.get(url, headers=auth(client, "FS_T_OUT")).status_code == 404     # teacher without scope
    assert client.get(url).status_code == 401                                       # anonymous


def test_resubmission_replaces_the_file_and_removes_the_old_one(client):
    old_url = client.get(f"{V1}/assignments/{ids['assignment']}/submissions", headers=auth(client, "FS_S1")).json()[0]["attachment_url"]
    new_data = b"%PDF-1.4\n" + b"y" * 300
    r = upload(client, "FS_S1", name="v2.pdf", data=new_data)
    assert r.status_code == 200, r.text
    new_url = r.json()["attachment_url"]
    assert new_url != old_url
    assert client.get(new_url, headers=auth(client, "FS_S1")).content == new_data
    assert client.get(old_url, headers=auth(client, "FS_S1")).status_code == 404
    assert stored_count() == 1  # no orphan left behind


def test_content_must_match_the_extension_and_size_is_capped(client):
    assert upload(client, "FS_S2", name="evil.pdf", data=b"<html><script>alert(1)</script></html>").status_code == 422
    too_big = b"%PDF-" + b"z" * (6 * 1024 * 1024)
    assert upload(client, "FS_S2", name="big.pdf", data=too_big).status_code == 413
    assert stored_count() == 1  # nothing was stored for the rejected uploads


def test_client_cannot_attach_an_internal_file_url(client):
    r = client.post(f"{V1}/assignments/{ids['assignment']}/submit", headers=auth(client, "FS_S2"),
                    json={"assignment_id": ids["assignment"], "content": "x",
                          "attachment_url": f"{V1}/assignments/files/whatever.pdf"})
    assert r.status_code == 422
