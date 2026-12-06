"""
Integration tests for teacher authorization scoping (patch 2).

Run from the repository root with the backend requirements installed:  python -m pytest tests -q

Fixture school
  Session "ACTIVE" (active) and "OLD" (inactive)
  Class 10 with sections A and B; subjects Math and Science
  T_math    teaches Math to section A only
  T_sci     teaches Science to all of class 10 (class-wide row)
  T_old     taught Math to class 10 only in the OLD session
  S_a (section A), S_b (section B)
  Doubts: S_a asked a Math doubt; S_b asked a Science doubt

Like tests/test_security_batch.py these were written against the patched code but could not be executed where
the patch was prepared, so a first failure means "look at it", not necessarily "the product is wrong".
"""
import datetime
import os

os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///./test_edwise.db"
os.environ["SECRET_KEY"] = "test-only-" + "s" * 48
os.environ["DEMO_MODE"] = "false"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.core.database import Base, SessionLocal, engine  # noqa: E402
from backend.app.core.rate_limit import reset_all_limiters  # noqa: E402
from backend.app.core.security import get_password_hash  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models.academics import AttendanceRecord, DoubtQuestion, Exam, Mark  # noqa: E402
from backend.app.models.institution import (  # noqa: E402
    AcademicSession, Class, ClassSubjectTeacher, Enrollment, Section, Student, Subject, Teacher,
)
from backend.app.models.user import User, UserRole  # noqa: E402

API = "/api/v1"
PW = "Sup3r-secret-pw"
ids = {}


def _user(db, username, role):
    u = User(username=username, hashed_password=get_password_hash(PW), role=role, is_active=True, is_verified=True)
    db.add(u)
    db.flush()
    return u


def _teacher(db, code):
    u = _user(db, code, UserRole.TEACHER)
    t = Teacher(employee_id=code, full_name=f"Teacher {code}", user_id=u.id)
    db.add(t)
    db.flush()
    return t


def _student(db, adm, class_id, section_id, session_id):
    u = _user(db, adm, UserRole.STUDENT)
    st = Student(admission_number=adm, full_name=f"Student {adm}", class_id=class_id, section_id=section_id,
                 user_id=u.id, is_roster_claimed=True, contact_email=f"{adm.lower()}@example.org",
                 contact_phone="555-0100")
    db.add(st)
    db.flush()
    db.add(Enrollment(student_id=st.id, session_id=session_id, class_id=class_id, section_id=section_id, status="active"))
    return st


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:
        db = SessionLocal()
        today = datetime.date.today()
        active = AcademicSession(name="ACTIVE", start_date=today, end_date=today + datetime.timedelta(days=300), is_active=True)
        old = AcademicSession(name="OLD", start_date=today - datetime.timedelta(days=400),
                              end_date=today - datetime.timedelta(days=100), is_active=False)
        db.add_all([active, old])
        db.flush()
        cls = Class(name="Grade 10", session_id=active.id)
        db.add(cls)
        db.flush()
        sec_a, sec_b = Section(name="A", class_id=cls.id), Section(name="B", class_id=cls.id)
        math, sci = Subject(name="Math", code="MATH"), Subject(name="Science", code="SCI")
        db.add_all([sec_a, sec_b, math, sci])
        db.flush()

        t_math, t_sci, t_old = _teacher(db, "T_MATH"), _teacher(db, "T_SCI"), _teacher(db, "T_OLD")
        db.add_all([
            ClassSubjectTeacher(session_id=active.id, class_id=cls.id, section_id=sec_a.id, subject_id=math.id, teacher_id=t_math.id),
            ClassSubjectTeacher(session_id=active.id, class_id=cls.id, section_id=None, subject_id=sci.id, teacher_id=t_sci.id),
            ClassSubjectTeacher(session_id=old.id, class_id=cls.id, section_id=None, subject_id=math.id, teacher_id=t_old.id),
        ])
        s_a = _student(db, "S_A", cls.id, sec_a.id, active.id)
        s_b = _student(db, "S_B", cls.id, sec_b.id, active.id)
        _user(db, "scope_admin", UserRole.ADMINISTRATOR)

        db.add_all([
            DoubtQuestion(session_id=active.id, student_id=s_a.id, subject_id=math.id, question="Math doubt from A"),
            DoubtQuestion(session_id=active.id, student_id=s_b.id, subject_id=sci.id, question="Science doubt from B"),
        ])
        for subj, name in ((math, "Math test"), (sci, "Science test")):
            exam = Exam(session_id=active.id, class_id=cls.id, subject_id=subj.id, name=name,
                        date=today, max_marks=100.0)
            db.add(exam)
            db.flush()
            db.add(Mark(exam_id=exam.id, student_id=s_a.id, score=80.0))
        for subj in (math, sci):
            db.add(AttendanceRecord(session_id=active.id, class_id=cls.id, subject_id=subj.id,
                                    student_id=s_a.id, date=today, status="present"))
        db.commit()
        ids.update(session=active.id, cls=cls.id, s_a=s_a.id, s_b=s_b.id, math=math.id, sci=sci.id)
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


def token(client, username):
    r = client.post(f"{API}/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# ------------------------------------------------------------------------------------------- doubts

def test_teacher_sees_only_doubts_for_subjects_and_sections_they_teach(client):
    h = token(client, "T_MATH")
    seen = [d["question"] for d in client.get(f"{API}/doubts", headers=h, params={"session_id": ids["session"]}).json()]
    assert seen == ["Math doubt from A"]  # not the Science doubt, not section B

    h2 = token(client, "T_SCI")
    seen2 = [d["question"] for d in client.get(f"{API}/doubts", headers=h2, params={"session_id": ids["session"]}).json()]
    assert seen2 == ["Science doubt from B"]  # class-wide Science row; Math is not theirs


def test_teacher_cannot_answer_out_of_scope_doubt_but_can_answer_own(client):
    h = token(client, "T_MATH")
    all_doubts = client.get(f"{API}/doubts", headers=token(client, "scope_admin"), params={"session_id": ids["session"]}).json()
    science_doubt = next(d for d in all_doubts if d["subject_id"] == ids["sci"])
    math_doubt = next(d for d in all_doubts if d["subject_id"] == ids["math"])

    assert client.post(f"{API}/doubts/{science_doubt['id']}/answer", headers=h, json={"answer": "nope"}).status_code == 404
    ok = client.post(f"{API}/doubts/{math_doubt['id']}/answer", headers=h, json={"answer": "x = 4"})
    assert ok.status_code == 200 and ok.json()["answer"] == "x = 4"


# ------------------------------------------------------------------------------------------- student lists

def test_student_list_is_section_scoped_and_hides_contact_details(client):
    h = token(client, "T_MATH")
    rows = client.get(f"{API}/institution/students", headers=h).json()
    assert [r["admission_number"] for r in rows] == ["S_A"]
    assert rows[0]["contact_email"] is None and rows[0]["contact_phone"] is None and rows[0]["user_id"] is None

    by_class = client.get(f"{API}/institution/students", headers=h, params={"class_id": ids["cls"]}).json()
    assert [r["admission_number"] for r in by_class] == ["S_A"]  # class filter must not widen the section scope

    sci = client.get(f"{API}/institution/students", headers=token(client, "T_SCI")).json()
    assert sorted(r["admission_number"] for r in sci) == ["S_A", "S_B"]

    admin_rows = client.get(f"{API}/institution/students", headers=token(client, "scope_admin")).json()
    assert admin_rows[0]["contact_email"] is not None  # administrators keep full details


def test_student_detail_scope_and_pii(client):
    h = token(client, "T_MATH")
    assert client.get(f"{API}/students/{ids['s_b']}", headers=h).status_code == 404
    mine = client.get(f"{API}/students/{ids['s_a']}", headers=h)
    assert mine.status_code == 200 and mine.json()["contact_email"] is None


def test_assignment_from_a_past_session_grants_nothing(client):
    h = token(client, "T_OLD")
    assert client.get(f"{API}/students/{ids['s_a']}", headers=h).status_code == 404
    assert client.get(f"{API}/institution/students", headers=h).json() == []


# ------------------------------------------------------------------------------------------- analytics

def test_attendance_analytics_requires_a_target_for_teachers(client):
    h = token(client, "T_MATH")
    assert client.get(f"{API}/analytics/attendance", headers=h, params={"session_id": ids["session"]}).status_code == 422
    ok = client.get(f"{API}/analytics/attendance", headers=h, params={"session_id": ids["session"], "class_id": ids["cls"]})
    assert ok.status_code == 200
    # Math only, section A only: one present record in this fixture
    assert ok.json()["total_records"] == 1


def test_student_vs_class_shows_only_the_teachers_subjects(client):
    h = token(client, "T_MATH")
    r = client.get(f"{API}/analytics/student-vs-class/{ids['s_a']}", headers=h, params={"session_id": ids["session"]})
    assert r.status_code == 200
    assert {e["subject_name"] for e in r.json()["exams"]} == {"Math"}

    full = client.get(f"{API}/analytics/student-vs-class/{ids['s_a']}", headers=token(client, "scope_admin"),
                      params={"session_id": ids["session"]}).json()
    assert {e["subject_name"] for e in full["exams"]} == {"Math", "Science"}


def test_badges_never_contain_rank(client):
    h = token(client, "S_A")
    r = client.get(f"{API}/analytics/student-badges/{ids['s_a']}", headers=h, params={"session_id": ids["session"]})
    assert r.status_code == 200
    body = r.json()
    assert body["rank"] is None and body["total_students_in_class"] == 0
    assert "top_performer" not in {b["id"] for b in body["badges"]}


def test_lesson_plan_is_built_from_the_teachers_own_subject(client):
    h = token(client, "T_SCI")  # Science marks exist for S_A; T_SCI teaches Science class-wide
    ok = client.get(f"{API}/analytics/ai-lesson-plan/{ids['cls']}", headers=h, params={"session_id": ids["session"]})
    assert ok.status_code == 200 and ok.json()["focus_subject"] == "Science"


# ------------------------------------------------------------------------------------------- announcements

def test_only_administrators_can_post_school_wide_announcements(client):
    h = token(client, "T_MATH")
    body = {"session_id": ids["session"], "title": "Hello", "content": "Everyone"}
    assert client.post(f"{API}/announcements", headers=h, json=body).status_code == 403
    assert client.post(f"{API}/announcements", headers=h, json={**body, "class_id": ids["cls"]}).status_code == 200
    assert client.post(f"{API}/announcements", headers=token(client, "scope_admin"), json=body).status_code == 200


# ------------------------------------------------------------------------------------------- reports

def test_teacher_class_export_only_contains_their_sections(client):
    import io
    import openpyxl
    h = token(client, "T_MATH")
    r = client.get(f"{API}/reports/class/{ids['cls']}/excel", headers=h, params={"session_id": ids["session"]})
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    flat = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert "S_A" in flat and "S_B" not in flat


# ------------------------------------------------------------------------------------------- per-user budgets

def test_per_user_budget_stops_runaway_posting_without_affecting_other_users(client):
    body = {"session_id": ids["session"], "class_id": ids["cls"], "title": "Notice", "content": "x"}
    mine = token(client, "T_MATH")
    statuses = [client.post(f"{API}/announcements", headers=mine, json=body).status_code for _ in range(21)]
    assert statuses[:20] == [200] * 20 and statuses[20] == 429

    blocked = client.post(f"{API}/announcements", headers=mine, json=body)
    assert blocked.status_code == 429 and "retry-after" in blocked.headers

    other = client.post(f"{API}/announcements", headers=token(client, "T_SCI"), json=body)
    assert other.status_code == 200  # another user's budget is untouched
