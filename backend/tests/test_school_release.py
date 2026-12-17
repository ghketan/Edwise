from datetime import date
import secrets

import pyotp
from cryptography.fernet import Fernet
from backend.app.core.config import settings
from backend.app.models.academics import AttendanceRecord, Mark
from backend.app.models.user import RefreshSession
from backend.tests.conftest import make_token


def admin_headers(data):
    return {"Authorization": "Bearer " + make_token(data["admin"])}


def test_suspension_requires_new_login(client, db, test_data):
    headers = admin_headers(test_data)
    user = test_data["user_teacher_1"]
    url = f"/api/v1/users/{user.id}"
    original = client.post("/api/v1/auth/login", json={"username": user.username, "password": "password123"}).json()
    for flag in (False, True):
        assert client.put(url, json={"is_active": flag}, headers=headers).status_code == 200
    assert db.query(RefreshSession).filter_by(user_id=user.id).one().revoked_at
    assert client.get("/api/v1/auth/me", headers={
        "Authorization": "Bearer " + original["access_token"]}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={
        "refresh_token": original["refresh_token"]}).status_code == 401
    assert client.put(f"/api/v1/users/{test_data['admin'].id}", headers=headers,
                      json={"is_verified": False}).status_code == 403


def test_staff_totp_and_replay(client, db, test_data, monkeypatch):
    key = Fernet.generate_key()
    monkeypatch.setattr(settings, "MFA_ENCRYPTION_KEY", key.decode())
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DEMO_MODE", False)
    user = test_data["admin"]
    secret = pyotp.random_base32()
    user.mfa_secret = Fernet(key).encrypt(secret.encode()).decode()
    db.commit()
    body = {"username": user.username, "password": "password123"}
    url = "/api/v1/auth/login"
    assert client.post(url, json=body).status_code == 401
    body["otp"] = pyotp.TOTP(secret).now()
    result = client.post(url, json=body)
    assert result.status_code == 200
    assert client.post(url, json=body).status_code == 401
    assert client.get("/api/v1/auth/me", headers={
        "Authorization": "Bearer " + result.json()["access_token"]}).status_code == 200


def test_versioned_marks_and_csv(client, db, test_data):
    h = admin_headers(test_data)
    sid = test_data["session"].id
    exam = client.post("/api/v1/exams", headers=h, json={
        "name": "Versioned", "session_id": sid, "class_id": test_data["class_1"].id,
        "subject_id": test_data["subj_math"].id, "max_marks": 100, "date": str(date.today()),
    }).json()
    student = test_data["student_1"]
    row = {"student_id": student.id, "score": 44, "expected_version": 0}
    payload = {"exam_id": exam["id"], "entries": [row], "reason": "Review requested"}
    assert client.put("/api/v1/marks", headers=h, json=payload).status_code == 200
    row.update(score=88, expected_version=1)
    assert client.put("/api/v1/marks", headers=h, json=payload).status_code == 200
    row["score"] = 50
    assert client.put("/api/v1/marks", headers=h, json=payload).status_code == 409
    csv = f"Admission Number,Score,Version\n{student.admission_number},65,1\n"
    assert client.post("/api/v1/marks/upload-csv", headers=h, files={"file": ("a.csv", csv)},
                       data={"session_id": sid, "exam_id": exam["id"], "reason": "Requested change"}).status_code == 409
    assert db.query(Mark).filter_by(exam_id=exam["id"]).one().score == 88


def test_attendance_note_preservation_and_conflict(client, db, test_data):
    h = admin_headers(test_data)
    sub = test_data["subj_math"].id
    row = {"student_id": test_data["student_1"].id, "status": "late",
           "notes": "Bus delay", "expected_versions": {}}
    payload = {"class_id": test_data["class_1"].id, "session_id": test_data["session"].id,
               "subject_id": sub, "date": str(date.today()), "entries": [row]}
    url = "/api/v1/attendance"
    assert client.put(url, json=payload, headers=h).status_code == 200
    del row["notes"]
    row.update(status="present", expected_versions={str(sub): 1})
    assert client.put(url, json=payload, headers=h).status_code == 200
    assert client.put(url, json=payload, headers=h).status_code == 409
    assert db.query(AttendanceRecord).filter_by(student_id=row["student_id"]).one().notes == "Bus delay"


def test_operational_endpoints_and_body_limit(client, monkeypatch):
    token = secrets.token_urlsafe(40)
    monkeypatch.setattr(settings, "METRICS_TOKEN", token)
    assert client.get("/metrics").status_code == 404
    assert "edwise_http_seconds" in client.get("/metrics", headers={"Authorization": "Bearer " + token}).text
    monkeypatch.setattr(settings, "MAX_REQUEST_BYTES", 32)
    assert client.post("/api/v1/auth/login", content=iter([b"x" * 16, b"y" * 17])).status_code == 413
    monkeypatch.setattr("backend.app.main.ready", lambda: 1 / 0)
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200
