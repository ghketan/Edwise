from datetime import date, datetime, timezone
from io import BytesIO

import pytest
from openpyxl import load_workbook

from backend.app.core.config import settings
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.audit import AuditLog
from backend.app.models.institution import ClassSubjectTeacher, Section, Student
from backend.app.models.student_support import SupportCase
from backend.app.models.user import User, UserRole
from backend.app.services import weekly_review_service
from conftest import make_token

SUPPORT = "/api/v1/student-support"
TODAY = date(2026, 6, 14)


def auth(user):
    return {"Authorization": f"Bearer {make_token(user)}"}


def context(data, *, section=False):
    scope = {"session_id": data["session"].id, "class_id": data["class_1"].id, "subject_id": data["subj_math"].id}
    return {**scope, "section_id": data["section_1"].id} if section else scope


@pytest.fixture
def coordinator(db):
    user = User(username="academic_coordinator", role=UserRole.COORDINATOR, hashed_password="unused",
                is_active=True, is_verified=True)
    db.add(user)
    db.commit()
    return user


def assignment_path(user):
    return f"/api/v1/users/{user.id}/coordinator-scope"


def seed_case(db, data, student, section, owner, *, status="assigned", due="2026-06-04"):
    scope = {**context(data), "section_id": section.id}
    case = SupportCase(**scope, context_key=f"fixture-{student.id}", student_id=student.id, teacher_id=owner.id,
                       signal_key="test", evidence={"start_date": "2026-05-22", "end_date": "2026-06-01"},
                       status=status, action="Review the work", due_date=date.fromisoformat(due), recheck_date=TODAY)
    db.add(case)
    db.flush()
    return case


def add_event(db, case, action, status, at, note=None):
    db.add(AuditLog(entity_name="support_case", entity_id=case.id, action=f"support.{action}", timestamp=at, new_values={
        "status": status, "teacher_id": case.teacher_id, "due_date": case.due_date.isoformat(),
        "recheck_date": case.recheck_date.isoformat(), "evidence": case.evidence, "note": note,
    }))


def test_coordinator_scope_grants_and_revocations_apply_to_direct_requests(client, db, test_data, coordinator):
    data = test_data
    class_id = data["class_1"].id
    a = data["section_1"]
    b = Section(name="B", class_id=class_id)
    c = Section(name="C", class_id=class_id)
    db.add_all([b, c])
    db.flush()
    hidden = Student(admission_number="OUT-OF-SCOPE", full_name="Hidden student", class_id=class_id, section_id=c.id)
    db.add(hidden)
    db.flush()
    visible_case = seed_case(db, data, data["student_1"], a, data["teacher_1"])
    hidden_case = seed_case(db, data, hidden, c, data["teacher_2"])
    db.add(ClassSubjectTeacher(**context(data), section_id=c.id, teacher_id=data["teacher_2"].id))
    db.commit()
    coord_headers = auth(coordinator)
    admin = auth(data["admin"])
    assignment = assignment_path(coordinator)
    assert client.get(f"{SUPPORT}/review", params=context(data), headers=coord_headers).status_code == 404
    assert client.post(assignment, headers=coord_headers, json={"class_id": class_id}).status_code == 403

    for section in (a, b):
        granted = client.post(assignment, headers=admin, json={"class_id": class_id, "section_id": section.id})
        assert granted.status_code == 200, granted.text
    options = client.get(f"{SUPPORT}/coordination-options", headers=coord_headers,
                         params={"session_id": data["session"].id}).json()
    assert len(options) == 1 and {item["name"] for item in options[0]["sections"]} == {"A", "B"}
    cases = client.get(f"{SUPPORT}/follow-ups", params=context(data), headers=coord_headers).json()
    assert [item["id"] for item in cases] == [visible_case.id]
    teachers = client.get(f"{SUPPORT}/assignees", params=context(data), headers=coord_headers).json()
    assert [teacher["id"] for teacher in teachers] == [data["teacher_1"].id]
    for route in ("review", "follow-ups", "assignees", "weekly-review", "weekly-review/pdf", "weekly-review/excel"):
        assert client.get(f"{SUPPORT}/{route}", params={**context(data), "section_id": c.id}, headers=coord_headers).status_code == 404
    assert client.get(f"{SUPPORT}/follow-ups/{hidden_case.id}/history", headers=coord_headers).status_code == 404
    assert client.patch(f"{SUPPORT}/follow-ups/{hidden_case.id}", headers=coord_headers, json={
        "event": "action_taken", "expected_version": 1, "note": "Out of scope",
    }).status_code == 404
    assert client.patch(f"{SUPPORT}/follow-ups/{visible_case.id}", headers=coord_headers, json={
        "event": "action_taken", "expected_version": 1, "note": "Reviewed together",
    }).status_code == 200
    assert client.get("/api/v1/exams", params={"session_id": data["session"].id}, headers=coord_headers).status_code == 403
    assert client.get("/api/v1/attendance", params=context(data), headers=coord_headers).status_code == 403

    a_grant = next(item for item in granted.json()["assignments"] if item["section_id"] == a.id)
    assert client.delete(f"{assignment}/{a_grant['id']}", headers=admin).status_code == 200
    assert client.get(f"{SUPPORT}/follow-ups/{visible_case.id}/history", headers=coord_headers).status_code == 404
    whole = client.post(assignment, headers=admin, json={"class_id": class_id})
    assert whole.status_code == 200
    assert client.get(f"{SUPPORT}/follow-ups/{hidden_case.id}/history", headers=coord_headers).status_code == 200


def test_weekly_report_reconstructs_week_end_status_and_keeps_exports_scoped(client, db, test_data, coordinator, monkeypatch):
    monkeypatch.setattr(weekly_review_service, "school_today", lambda: TODAY)
    monkeypatch.setattr(settings, "SCHOOL_TIMEZONE", "Asia/Kolkata")
    data = test_data
    shared = context(data)
    a = data["section_1"]
    b = Section(name="B", class_id=shared["class_id"])
    db.add(b)
    db.flush()
    private = Student(admission_number="PRIVATE-SECTION", full_name="Other section student", class_id=shared["class_id"], section_id=b.id)
    db.add(private)
    db.flush()
    student = data["student_1"]
    student.full_name = "=Test <Student>"
    owner = data["teacher_1"]
    case = seed_case(db, data, student, a, owner, status="checked")
    carried = seed_case(db, data, data["student_2"], a, owner, due="2026-06-20")
    hidden = seed_case(db, data, private, b, owner)

    def utc(day, hour=12, minute=0):
        return datetime(2026, 6, day, hour, minute, tzinfo=timezone.utc)

    add_event(db, carried, "assign", "assigned", datetime(2026, 5, 31, tzinfo=timezone.utc))
    add_event(db, case, "assign", "assigned", utc(7, 18, 29))  # 23:59 on June 7 at school
    add_event(db, case, "action_taken", "action_taken", utc(7, 18, 30))  # June 8 at school
    add_event(db, case, "action_taken", "action_taken", utc(9))  # still one case in the metric
    add_event(db, case, "check_in", "checked", utc(12), note="Private case note")
    add_event(db, hidden, "assign", "assigned", utc(11))
    for day, pupil, section, status in [(4, student, a, "absent"), (12, student, a, "present"),
                                         (12, data["student_2"], a, "excused"), (12, private, b, "present")]:
        db.add(AttendanceRecord(**shared, section_id=section.id, student_id=pupil.id, date=date(2026, 6, day), status=status))
    exam = Exam(**shared, section_id=a.id, date=date(2026, 6, 12), name="Quiz", max_marks=10)
    db.add(exam)
    db.flush()
    db.add(Mark(exam_id=exam.id, student_id=student.id, score=0))
    db.commit()

    admin = auth(data["admin"])
    assert client.post(assignment_path(coordinator), headers=admin, json={"class_id": shared["class_id"],
                      "section_id": a.id}).status_code == 200
    query = {**shared, "week_end": TODAY.isoformat()}
    coord_headers = auth(coordinator)
    result = client.get(f"{SUPPORT}/weekly-review", params=query, headers=coord_headers)
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["current"]["start"] == "2026-06-08"
    assert report["previous"]["end"] == "2026-06-07"
    assert report["section_names"] == ["A"]
    counts = {item["label"]: (item["current"], item["previous"]) for item in report["metrics"]}
    assert list(counts.values()) == [(0, 1), (1, 0), (1, 0), (1, 2), (0, 1), (1, 1), (1, 0)]
    assert report["previous"]["cases"][0]["id"] == case.id
    assert report["previous"]["cases"][0]["overdue"] is True
    assert hidden.id not in {item["id"] for window in (report["current"], report["previous"]) for item in window["cases"]}
    assert "Private case note" not in result.text

    excel = client.get(f"{SUPPORT}/weekly-review/excel", params=query, headers=coord_headers)
    assert excel.status_code == 200, excel.text
    workbook = load_workbook(BytesIO(excel.content))
    assert workbook.sheetnames == ["Weekly comparison", "Current week cases", "Previous week cases"]
    assert workbook["Previous week cases"]["A1"].value == "Case"
    previous_rows = list(workbook["Previous week cases"].values)
    assert previous_rows[1][1] == "'=Test <Student>"
    assert "PRIVATE-SECTION" not in str(previous_rows)
    sheet_values = list(workbook["Weekly comparison"].values)
    assert ("Overdue at week end", 0, 1, -1) in sheet_values
    workbook.close()

    pdf = client.get(f"{SUPPORT}/weekly-review/pdf", params=query, headers=coord_headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF-")
    assert client.get(f"{SUPPORT}/weekly-review/pdf", params=query, headers=auth(data["user_teacher_1"])).status_code == 403
    exports = db.query(AuditLog).filter_by(user_id=coordinator.id, entity_name="weekly_review").all()
    assert {event.action for event in exports} == {"weekly_review.exported_excel", "weekly_review.exported_pdf"}
