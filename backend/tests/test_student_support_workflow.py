import io
import json
from datetime import date

import pytest
from openpyxl import Workbook

from backend.app.core.exceptions import ValidationError
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.institution import ClassSubjectTeacher, Enrollment, Section
from backend.app.models.student_support import SchoolImportRun
from backend.app.services import school_import_service, student_support_service
from conftest import make_token

IMPORTS = "/api/v1/school-imports"
SUPPORT = "/api/v1/student-support"
TODAY = date(2026, 6, 10)


@pytest.fixture(autouse=True)
def school_date(monkeypatch):
    monkeypatch.setattr(school_import_service, "school_today", lambda: TODAY)
    monkeypatch.setattr(student_support_service, "school_today", lambda: TODAY)


def auth(data, account="admin"):
    return {"Authorization": f"Bearer {make_token(data[f'user_{account}'])}"}


def context(data):
    return {"session_id": data["session"].id, "class_id": data["class_1"].id,
            "section_id": data["section_1"].id, "subject_id": data["subj_math"].id}


def upload(client, route, data, content, config=None, filename="records.csv", **fields):
    if config is not None:
        fields["config"] = json.dumps(config)
    return client.post(f"{IMPORTS}/{route}", files={"file": (filename, content)}, data=fields, headers=auth(data))


def add_attendance(db, data, student, when, status="present", notes=None):
    row = AttendanceRecord(**context(data), student_id=data[student].id, date=when, status=status, notes=notes)
    db.add(row)
    db.commit()
    return row


def add_exam(db, data, when, maximum):
    exam = Exam(**context(data), name=f"Quiz {when.day}", exam_type="quiz", date=when, max_marks=maximum)
    db.add(exam)
    db.commit()
    return exam


def test_erp_attendance_preview_apply_retry_and_stale_confirmation(client, db, test_data):
    data = test_data
    existing = add_attendance(db, data, "student_1", TODAY, "present", "Teacher note")
    assert client.get(f"{IMPORTS}/profiles", headers=auth(data, "teacher_1")).status_code == 403
    saved = client.post(f"{IMPORTS}/profiles", headers=auth(data), json={
        "name": "School ERP attendance", "kind": "attendance", "date_format": "DD/MM/YYYY",
        "column_map": {"student": "Adm No", "date": "Register Date", "status": "Day Status"},
    })
    assert saved.status_code == 201, saved.text
    config = {"target": context(data), "profile_id": saved.json()["id"]}
    content = b"Adm No,Register Date,Day Status\nSTU001,10/06/2026,A\nSTU002,09/06/2026,E\n"

    invalid = upload(client, "preview", data, content + b"1,11/06/2026,P\nSTU999,11/06/2026,P\n", config)
    assert invalid.status_code == 200, invalid.text
    assert invalid.json()["counts"]["error"] == 2
    assert invalid.json()["confirmation"] is None
    assert db.query(AttendanceRecord).count() == 1

    response = upload(client, "preview", data, content, config)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["counts"] == {"add": 1, "update": 1, "unchanged": 0, "skipped": 0, "error": 0}
    assert preview["rows"][0]["after"] == {"status": "absent", "notes": "Teacher note"}

    existing.status = "late"
    db.commit()
    reason = "Reconcile the approved school register"
    stale = upload(client, "apply", data, content, config, confirmation=preview["confirmation"], reason=reason)
    assert stale.status_code == 409, stale.text
    assert db.query(AttendanceRecord).count() == 1

    confirmation = upload(client, "preview", data, content, config).json()["confirmation"]
    applied = upload(client, "apply", data, content, config, confirmation=confirmation, reason=reason)
    assert applied.status_code == 200, applied.text
    retry = upload(client, "apply", data, content, config, confirmation=confirmation, reason=reason)
    assert retry.json()["id"] == applied.json()["id"]
    again = upload(client, "preview", data, content, config).json()
    assert again["counts"]["unchanged"] == 2
    assert db.query(SchoolImportRun).count() == 1
    assert db.query(AttendanceRecord).count() == 2
    db.refresh(existing)
    assert (existing.status, existing.notes) == ("absent", "Teacher note")


def test_excel_marks_keep_blank_zero_and_absence_distinct(client, db, test_data):
    data = test_data
    exam = add_exam(db, data, TODAY, 20)
    preserved = Mark(exam_id=exam.id, student_id=data["student_2"].id, score=17, remarks="Existing feedback")
    db.add(preserved)
    db.commit()
    target = context(data)
    target.pop("subject_id")
    config = {"target": {**target, "exam_id": exam.id}, "mapping": {
        "kind": "marks", "column_map": {"student": "Student Ref", "score": "Result", "absent": "Absent"},
    }}

    def workbook(score):
        sheet_file = io.BytesIO()
        sheet = Workbook()
        sheet.active.append(["Student Ref", "Result", "Absent"])
        sheet.active.append(["STU001", score, "no"])
        sheet.active.append(["STU002", None, "no"])
        sheet.active.append(["STU999", None, "yes"])
        sheet.save(sheet_file)
        return sheet_file.getvalue()

    formula = upload(client, "preview", data, workbook("=0"), config, filename="marks.xlsx")
    assert formula.status_code == 200, formula.text
    assert formula.json()["confirmation"] is None
    assert "formulas" in formula.json()["rows"][0]["detail"]
    content = workbook(0)
    preview = upload(client, "preview", data, content, config, filename="marks.xlsx")
    assert preview.status_code == 200, preview.text
    assert preview.json()["counts"] == {"add": 2, "update": 0, "unchanged": 0, "skipped": 1, "error": 0}
    applied = upload(client, "apply", data, content, config, filename="marks.xlsx",
                     confirmation=preview.json()["confirmation"], reason="Term mark entry")
    assert applied.status_code == 200, applied.text
    marks = {mark.student_id: mark for mark in db.query(Mark).filter_by(exam_id=exam.id).all()}
    assert marks[data["student_1"].id].score == 0
    assert marks[data["student_2"].id].score == 17
    assert marks[data["student_2"].id].remarks == "Existing feedback"
    assert marks[data["student_unclaimed"].id].is_absent
    assert marks[data["student_unclaimed"].id].score is None


def test_multi_date_import_rolls_back_prior_rows_on_write_failure(client, db, test_data, monkeypatch):
    data = test_data
    config = {"target": context(data), "mapping": {"kind": "attendance",
              "column_map": {"student": "Admission", "date": "Date", "status": "Status"}}}
    content = b"Admission,Date,Status\nSTU001,2026-06-09,P\nSTU001,2026-06-10,P\n"
    preview = upload(client, "preview", data, content, config)
    assert preview.status_code == 200, preview.text
    save_attendance = school_import_service.save_attendance

    def reject_second_date(session, batch, **kwargs):
        if batch.date == TODAY:
            raise ValidationError("The enrollment changed while applying the import")
        return save_attendance(session, batch, **kwargs)

    monkeypatch.setattr(school_import_service, "save_attendance", reject_second_date)
    applied = upload(client, "apply", data, content, config, confirmation=preview.json()["confirmation"],
                     reason="Reconcile school register")
    assert applied.status_code == 422, applied.text
    assert db.query(AttendanceRecord).count() == 0
    assert db.query(SchoolImportRun).count() == 0


def test_review_combines_supported_evidence_and_tracks_scoped_follow_up(client, db, test_data):
    data = test_data
    ctx = context(data)
    query = {**ctx, "min_attendance": 1, "as_of": TODAY.isoformat()}
    old_date = date(2026, 6, 8)
    add_attendance(db, data, "student_1", old_date, "excused")
    add_attendance(db, data, "student_1", TODAY, "absent")
    add_attendance(db, data, "student_2", TODAY, "present")  # earlier register row is missing
    first, last = add_exam(db, data, old_date, 100), add_exam(db, data, TODAY, 10)
    db.add_all([
        Mark(exam_id=first.id, student_id=data["student_1"].id, score=80),
        Mark(exam_id=last.id, student_id=data["student_1"].id, score=4),
        Mark(exam_id=first.id, student_id=data["student_2"].id, score=80),
        Mark(exam_id=last.id, student_id=data["student_2"].id, is_absent=True),
    ])
    other_section = Section(class_id=ctx["class_id"], name="B")
    db.add(other_section)
    db.flush()
    db.add(ClassSubjectTeacher(**{**ctx, "section_id": other_section.id}, teacher_id=data["teacher_2"].id))
    db.commit()

    reviewed = client.get(f"{SUPPORT}/review", params=query, headers=auth(data))
    assert reviewed.status_code == 200, reviewed.text
    queue = reviewed.json()
    assert queue["students_reviewed"] == 3
    assert queue["limited_attendance"] == 2 and queue["limited_marks"] == 2
    assert len(queue["items"]) == 1
    alert = queue["items"][0]
    assert alert["student_id"] == data["student_1"].id
    assert alert["evidence"]["attendance"]["recorded"] == 1
    assert alert["evidence"]["attendance"]["excused"] == 1
    assert alert["evidence"]["marks"]["drop_points"] == 40
    assert client.get(f"{SUPPORT}/review", params=query, headers=auth(data, "teacher_2")).status_code == 404
    assert client.get(f"{SUPPORT}/review", params=query, headers=auth(data, "student_1")).status_code == 403

    plan = {"teacher_id": data["teacher_1"].id, "action": "Review the last quiz together",
            "due_date": "2026-06-10", "recheck_date": "2026-06-12"}
    decision = {"query": query, "student_id": alert["student_id"], "signal_key": alert["signal_key"],
                "expected_version": 0, "decision": "assign", "plan": plan}
    rejected = client.post(f"{SUPPORT}/decisions", headers=auth(data), json={
        **decision, "plan": {**plan, "teacher_id": data["teacher_2"].id},
    })
    assert rejected.status_code == 422, rejected.text
    assigned = client.post(f"{SUPPORT}/decisions", headers=auth(data), json=decision)
    assert assigned.status_code == 201, assigned.text
    assert client.post(f"{SUPPORT}/decisions", headers=auth(data), json=decision).status_code == 409

    case_path = f"{SUPPORT}/follow-ups/{assigned.json()['id']}"
    assert client.get(f"{case_path}/history", headers=auth(data, "teacher_2")).status_code == 404
    action = {"expected_version": 1, "event": "action_taken", "note": "Worked through two examples"}
    assert client.patch(case_path, headers=auth(data, "teacher_2"), json=action).status_code == 404
    assert client.patch(case_path, headers=auth(data, "teacher_1"), json=action).status_code == 200
    assert client.patch(case_path, headers=auth(data, "teacher_1"), json=action).status_code == 409

    check_in = {"expected_version": 2, "event": "check_in", "note": "Ran a comparable short quiz",
                "outcome": "improved", "measure": "marks", "observed": 8, "possible": 10}
    checked = client.patch(case_path, headers=auth(data, "teacher_1"), json=check_in)
    assert checked.status_code == 200, checked.text
    history = client.get(f"{case_path}/history", headers=auth(data, "teacher_1")).json()
    assert [entry["action"] for entry in history] == ["support.check_in", "support.action_taken", "support.assign"]
    assert history[0]["new_values"]["observed"] == 8
    assert history[0]["new_values"]["evidence"] == alert["evidence"]
    cases = client.get(f"{SUPPORT}/follow-ups", params=ctx, headers=auth(data, "teacher_1")).json()
    assert cases[0]["status"] == "checked"
    assert cases[0]["outcome"] == "improved"
    checked_queue = client.get(f"{SUPPORT}/review", params=query, headers=auth(data)).json()
    assert checked_queue["items"][0]["actionable"] is False

    assert client.patch(case_path, headers=auth(data), json={"event": "reopen", "expected_version": 3,
        "note": "Follow-up next week", "plan": {**plan, "due_date": "2026-06-17", "recheck_date": "2026-06-19"},
    }).status_code == 200

    db.add(ClassSubjectTeacher(**ctx, teacher_id=data["teacher_2"].id))
    db.commit()
    reassigned = client.patch(case_path, headers=auth(data), json={"event": "reassign", "expected_version": 4,
        "note": "Teacher Two will run the next check-in", "teacher_id": data["teacher_2"].id,
    })
    assert reassigned.status_code == 200, reassigned.text
    assert client.get(f"{case_path}/history", headers=auth(data, "teacher_1")).status_code == 404
    assert client.get(f"{case_path}/history", headers=auth(data, "teacher_2")).status_code == 200

    enrollment = db.query(Enrollment).filter_by(student_id=alert["student_id"], session_id=ctx["session_id"]).one()
    enrollment.section_id = other_section.id
    db.commit()
    assert client.get(f"{case_path}/history", headers=auth(data, "teacher_2")).status_code == 404
    moved = client.patch(case_path, headers=auth(data), json={"event": "reassign", "expected_version": 5,
        "note": "Reassign after transfer", "teacher_id": data["teacher_1"].id,
    })
    assert moved.status_code == 409, moved.text
