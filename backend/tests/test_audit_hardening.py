from datetime import date, datetime, timedelta, timezone
import os
import pytest
from backend.app.core import config as core_config
from backend.app.core.config import settings
from backend.app.core.file_store import delete_local_file
from backend.app.models.academics import Assignment
from backend.app.models.files import StoredFile
from backend.app.models.user import RefreshSession
from backend.tests.conftest import make_token


# ==============================================================================
# Item 05: Atomic replacement & cleanup of superseded assignment uploads
# ==============================================================================
def test_replaced_upload_deleted_on_file_to_text_and_file_to_link_and_preserved_on_failure(
    client, db, test_data
):
    s_headers = {
        "Authorization": f"Bearer {make_token(test_data['user_student_1'], student_id=test_data['student_1'].id)}"
    }
    t_headers = {
        "Authorization": f"Bearer {make_token(test_data['user_teacher_1'], teacher_id=test_data['teacher_1'].id)}"
    }

    asg = Assignment(
        session_id=test_data["session"].id,
        class_id=test_data["class_1"].id,
        subject_id=test_data["subj_math"].id,
        teacher_id=test_data["teacher_1"].id,
        title="Atomic Cleanup Homework",
        max_points=100.0,
        due_date=datetime.now(timezone.utc) + timedelta(days=5),
    )
    db.add(asg)
    db.commit()
    db.refresh(asg)

    # 1. Upload initial file
    pdf_bytes_1 = b"%PDF-1.4 First uploaded file"
    r1 = client.post(
        f"/api/v1/assignments/{asg.id}/submit-file",
        files={"file": ("first.pdf", pdf_bytes_1, "application/pdf")},
        data={"content": "First upload"},
        headers=s_headers,
    )
    assert r1.status_code == 200
    file1_name = r1.json()["attachment_url"].split("/")[-1]
    assert db.query(StoredFile).filter(StoredFile.kind == "submission", StoredFile.name == file1_name).first() is not None

    # 2. File-to-text JSON resubmission deletes superseded DB blob atomically
    r2 = client.post(
        f"/api/v1/assignments/{asg.id}/submit",
        json={"assignment_id": asg.id, "content": "Text-only resubmission", "attachment_url": None},
        headers=s_headers,
    )
    assert r2.status_code == 200
    assert r2.json()["attachment_url"] is None
    assert db.query(StoredFile).filter(StoredFile.kind == "submission", StoredFile.name == file1_name).first() is None
    assert client.get(f"/api/v1/assignments/files/{file1_name}", headers=s_headers).status_code == 404

    # 3. Upload second file, then file-to-link JSON resubmission deletes second DB blob
    pdf_bytes_2 = b"%PDF-1.4 Second uploaded file"
    r3 = client.post(
        f"/api/v1/assignments/{asg.id}/submit-file",
        files={"file": ("second.pdf", pdf_bytes_2, "application/pdf")},
        data={"content": "Second upload"},
        headers=s_headers,
    )
    assert r3.status_code == 200
    file2_name = r3.json()["attachment_url"].split("/")[-1]
    assert db.query(StoredFile).filter(StoredFile.kind == "submission", StoredFile.name == file2_name).first() is not None

    r4 = client.post(
        f"/api/v1/assignments/{asg.id}/submit",
        json={
            "assignment_id": asg.id,
            "content": "External link resubmission",
            "attachment_url": "https://example.com/homework-solution",
        },
        headers=s_headers,
    )
    assert r4.status_code == 200
    assert r4.json()["attachment_url"] == "https://example.com/homework-solution"
    assert db.query(StoredFile).filter(StoredFile.kind == "submission", StoredFile.name == file2_name).first() is None

    # 4. Upload third file, grade it, then attempt a failed replacement -> third file must survive and fourth must not orphan
    pdf_bytes_3 = b"%PDF-1.4 Third graded file"
    r5 = client.post(
        f"/api/v1/assignments/{asg.id}/submit-file",
        files={"file": ("third.pdf", pdf_bytes_3, "application/pdf")},
        data={"content": "Final upload"},
        headers=s_headers,
    )
    assert r5.status_code == 200
    sub_id = r5.json()["id"]
    file3_name = r5.json()["attachment_url"].split("/")[-1]

    grade_resp = client.put(
        f"/api/v1/assignments/submissions/{sub_id}/grade",
        json={"points_awarded": 95.0, "feedback": "Well done"},
        headers=t_headers,
    )
    assert grade_resp.status_code == 200

    # Failed replacement (graded submission -> 409)
    before_count = db.query(StoredFile).filter(StoredFile.kind == "submission").count()
    r_fail = client.post(
        f"/api/v1/assignments/{asg.id}/submit-file",
        files={"file": ("fourth.pdf", b"%PDF-1.4 Should not persist", "application/pdf")},
        data={"content": "Attempted overwrite"},
        headers=s_headers,
    )
    assert r_fail.status_code == 409
    assert db.query(StoredFile).filter(StoredFile.kind == "submission", StoredFile.name == file3_name).first() is not None
    assert db.query(StoredFile).filter(StoredFile.kind == "submission").count() == before_count


def test_delete_local_file_retries_transient_os_error(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config.settings, "BASE_DIR", str(tmp_path))
    sub_dir = tmp_path / "uploads" / "assignments"
    sub_dir.mkdir(parents=True)
    target = sub_dir / "transient.pdf"
    target.write_bytes(b"%PDF-1.4 test")

    real_remove = os.remove
    attempts = {"count": 0}

    def flaky_remove(path):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise PermissionError("Simulated transient file lock")
        return real_remove(path)

    monkeypatch.setattr(os, "remove", flaky_remove)
    assert delete_local_file("submission", "transient.pdf", retries=3, delay_seconds=0.001) is True
    assert attempts["count"] == 2
    assert not target.exists()


# ==============================================================================
# Item 06: Refresh token rotation, reuse revocation, and logout invalidation
# ==============================================================================
def test_refresh_token_rotation_reuse_revocation_and_logout(client, db, test_data):
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "STU001", "password": "password123"},
    )
    assert login_resp.status_code == 200
    tok1 = login_resp.json()

    # First refresh rotates token successfully
    ref1 = client.post("/api/v1/auth/refresh", json={"refresh_token": tok1["refresh_token"]})
    assert ref1.status_code == 200
    tok2 = ref1.json()
    assert tok2["refresh_token"] != tok1["refresh_token"]

    # Replaying the already-consumed tok1 refresh token fails AND revokes the session family
    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": tok1["refresh_token"]})
    assert replay.status_code == 401

    # Because tok1 was replayed, tok2 (same session family) is also revoked
    after_replay = client.post("/api/v1/auth/refresh", json={"refresh_token": tok2["refresh_token"]})
    assert after_replay.status_code == 401

    # Fresh login + logout revokes the new refresh session immediately
    login_resp2 = client.post(
        "/api/v1/auth/login",
        json={"username": "STU001", "password": "password123"},
    )
    assert login_resp2.status_code == 200
    tok3 = login_resp2.json()
    logout_resp = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {tok3['access_token']}"},
    )
    assert logout_resp.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": tok3["refresh_token"]}).status_code == 401

    active_sessions = db.query(RefreshSession).filter(
        RefreshSession.user_id == test_data["user_student_1"].id,
        RefreshSession.revoked_at.is_(None),
    ).count()
    assert active_sessions == 0


# ==============================================================================
# Item 07: Consistent school-timezone calendar date for future & 14-day window
# ==============================================================================
def test_attendance_date_policy_around_midnight_and_14_day_boundary(client, test_data, monkeypatch):
    t1_headers = {
        "Authorization": f"Bearer {make_token(test_data['user_teacher_1'], teacher_id=test_data['teacher_1'].id)}"
    }
    admin_headers = {"Authorization": f"Bearer {make_token(test_data['user_admin'])}"}

    # At 2026-12-17 20:00 UTC:
    # - In UTC it is 2026-12-17
    # - In Asia/Kolkata (UTC+5:30) it is ALREADY 2026-12-18 01:30!
    fixed_utc = datetime(2026, 12, 17, 20, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(settings, "SCHOOL_TIMEZONE", "Asia/Kolkata")
    assert core_config.school_today(fixed_utc) == date(2026, 12, 18)

    monkeypatch.setattr("backend.app.api.v1.attendance.school_today", lambda: date(2026, 12, 18))
    monkeypatch.setattr("backend.app.services.academics_service.school_today", lambda: date(2026, 12, 18))

    def _put(att_date, headers, status="present", reason=None):
        body = {
            "session_id": test_data["session"].id,
            "class_id": test_data["class_1"].id,
            "subject_id": test_data["subj_math"].id,
            "date": att_date.isoformat(),
            "entries": [{"student_id": test_data["student_1"].id, "status": status}],
        }
        if reason:
            body["reason"] = reason
        return client.put("/api/v1/attendance", json=body, headers=headers)

    # School today (2026-12-18) is allowed
    assert _put(date(2026, 12, 18), t1_headers).status_code == 200

    # School tomorrow (2026-12-19) is rejected even though previous code allowed +1 day
    resp_future = _put(date(2026, 12, 19), t1_headers)
    assert resp_future.status_code == 422
    assert "future date" in resp_future.json()["detail"].lower()

    # Exact 14-day boundary (2026-12-04) is allowed for teacher
    boundary_ok = date(2026, 12, 18) - timedelta(days=settings.ATTENDANCE_EDIT_WINDOW_DAYS)
    assert _put(boundary_ok, t1_headers).status_code == 200

    # 15 days back (2026-12-03) is rejected for teacher, allowed for admin
    boundary_too_old = boundary_ok - timedelta(days=1)
    assert _put(boundary_too_old, t1_headers).status_code == 422
    assert _put(boundary_too_old, admin_headers).status_code == 200


# ==============================================================================
# Item 08: Batched marks prefetch & single flush in CSV import
# ==============================================================================
def test_csv_import_batches_mark_reads_and_enforces_justification(client, db, test_data):
    from sqlalchemy import event
    from backend.app.models.academics import Exam
    from backend.app.models.institution import Enrollment, Student

    t1_headers = {
        "Authorization": f"Bearer {make_token(test_data['user_teacher_1'], teacher_id=test_data['teacher_1'].id)}"
    }

    exam = Exam(
        session_id=test_data["session"].id,
        class_id=test_data["class_1"].id,
        subject_id=test_data["subj_math"].id,
        name="Batch Prefetch Quiz",
        date=date.today(),
        max_marks=100.0,
    )
    db.add(exam)

    extra_students = []
    for i in range(10):
        st = Student(
            admission_number=f"CSVBATCH{i:03d}",
            full_name=f"Batch Student {i}",
            class_id=test_data["class_1"].id,
            section_id=test_data["section_1"].id,
            is_roster_claimed=False,
        )
        db.add(st)
        extra_students.append(st)
    db.flush()
    for i, st in enumerate(extra_students):
        db.add(
            Enrollment(
                student_id=st.id,
                session_id=test_data["session"].id,
                class_id=test_data["class_1"].id,
                section_id=test_data["section_1"].id,
                roll_number=f"B{i:02d}",
            )
        )
    db.commit()

    csv_lines = ["Admission Number,Exam ID,Score"] + [
        f"CSVBATCH{i:03d},{exam.id},{70 + i}" for i in range(10)
    ]
    csv_payload = "\n".join(csv_lines).encode("utf-8")

    mark_selects = []

    def count_mark_selects(conn, cursor, statement, parameters, context, executemany):
        normalized = " ".join(statement.lower().split())
        if normalized.startswith("select") and " from marks " in f"{normalized} ":
            mark_selects.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", count_mark_selects)
    try:
        resp = client.post(
            "/api/v1/marks/upload-csv",
            files={"file": ("marks.csv", csv_payload, "text/csv")},
            data={"session_id": str(test_data["session"].id)},
            headers=t1_headers,
        )
    finally:
        event.remove(engine, "before_cursor_execute", count_mark_selects)

    assert resp.status_code == 200
    assert resp.json()["imported_count"] == 10
    # 10 rows -> strictly 1 batched SELECT on marks (not 20 per-row SELECTs)
    assert len(mark_selects) == 1

    # Re-import with modified scores: missing reason must be rejected with 422
    updated_csv = ("\n".join(["Admission Number,Exam ID,Score"] + [
        f"CSVBATCH{i:03d},{exam.id},{75 + i}" for i in range(10)
    ])).encode("utf-8")
    resp_no_reason = client.post(
        "/api/v1/marks/upload-csv",
        files={"file": ("marks.csv", updated_csv, "text/csv")},
        data={"session_id": str(test_data["session"].id), "reason": "   "},
        headers=t1_headers,
    )
    assert resp_no_reason.status_code == 422

    # With a valid justification reason, re-import updates all 10 with 1 batched SELECT on marks
    mark_selects.clear()
    event.listen(engine, "before_cursor_execute", count_mark_selects)
    try:
        resp_ok = client.post(
            "/api/v1/marks/upload-csv",
            files={"file": ("marks.csv", updated_csv, "text/csv")},
            data={
                "session_id": str(test_data["session"].id),
                "reason": "Re-evaluated section B question 4 scores",
            },
            headers=t1_headers,
        )
    finally:
        event.remove(engine, "before_cursor_execute", count_mark_selects)

    assert resp_ok.status_code == 200
    assert resp_ok.json()["imported_count"] == 10
    assert len(mark_selects) == 1


# ==============================================================================
# Item 09: ML artifact path validation, SHA-256 integrity, and training isolation
# ==============================================================================
def test_ml_artifact_integrity_and_path_validation_and_training_separation(tmp_path, monkeypatch):
    from backend.app.ml_engine.trainer import train_and_save_artifacts
    from backend.app.services import ml_service

    approved_dir = tmp_path / "approved"
    training_dir = tmp_path / "training"
    approved_dir.mkdir()
    training_dir.mkdir()

    # 1. Training writes to MODEL_TRAINING_OUTPUT_DIR without touching approved MODEL_ARTIFACTS_DIR
    monkeypatch.setattr(settings, "MODEL_ARTIFACTS_DIR", str(approved_dir))
    monkeypatch.setattr(settings, "MODEL_TRAINING_OUTPUT_DIR", str(training_dir))
    ml_service._ARTIFACT_CACHE.clear()

    meta = train_and_save_artifacts()
    assert (training_dir / "checksums.json").is_file()
    assert (training_dir / "regression_v1.joblib").is_file()
    assert not (approved_dir / "regression_v1.joblib").exists()
    assert "artifact_sha256" in meta["regression"]

    # 2. Point inference at the trained directory (simulating promotion) -> loads cleanly
    monkeypatch.setattr(settings, "MODEL_ARTIFACTS_DIR", str(training_dir))
    ml_service._ARTIFACT_CACHE.clear()
    reg_path = str(training_dir / "regression_v1.joblib")
    assert ml_service.resolve_artifact_path(reg_path) == os.path.realpath(reg_path)
    assert ml_service._load_artifact_cached(reg_path) is not None

    # 3. Non-.joblib files and files outside MODEL_ARTIFACTS_DIR are rejected
    assert ml_service.resolve_artifact_path(str(training_dir / "metadata.json")) is None
    outside = tmp_path / "evil.joblib"
    outside.write_bytes(b"not-a-valid-artifact")
    assert ml_service.resolve_artifact_path(str(outside)) is None

    # 4. Tampering with an approved .joblib artifact fails SHA-256 verification and refuses joblib.load
    ml_service._ARTIFACT_CACHE.clear()
    with open(reg_path, "ab") as fh:
        fh.write(b"tampered")
    assert ml_service._load_artifact_cached(reg_path) is None


# ==============================================================================
# Item 14: Shared atomic rate-limit counters across instances & restarts
# ==============================================================================
def test_shared_database_rate_limit_store_consistent_across_instances_and_restart(tmp_path):
    from sqlalchemy import create_engine
    from backend.app.core.rate_limit import (
        DatabaseRateLimitStore,
        RateLimitExceeded,
        SlidingWindowLimiter,
    )

    db_file = tmp_path / "shared_rl.db"
    now = [1000.0]

    # Two independent engines/stores simulating two separate worker processes
    engine_worker_1 = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    engine_worker_2 = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    try:
        store_1 = DatabaseRateLimitStore(engine_worker_1, clock=lambda: now[0])
        store_2 = DatabaseRateLimitStore(engine_worker_2, clock=lambda: now[0])

        limiter_worker_1 = SlidingWindowLimiter(limit=3, window_seconds=60, name="shared_login", store=store_1)
        limiter_worker_2 = SlidingWindowLimiter(limit=3, window_seconds=60, name="shared_login", store=store_2)

        # Worker 1 takes 2 slots, Worker 2 takes 1 slot -> total 3 reached
        limiter_worker_1.check_and_hit("203.0.113.10")
        limiter_worker_1.check_and_hit("203.0.113.10")
        limiter_worker_2.check_and_hit("203.0.113.10")

        # Both Worker 1 and Worker 2 now block the 4th request
        with pytest.raises(RateLimitExceeded):
            limiter_worker_1.check_and_hit("203.0.113.10")
        with pytest.raises(RateLimitExceeded):
            limiter_worker_2.check_and_hit("203.0.113.10")

        # Simulated process restart: brand-new store & limiter still enforce persisted limit
        store_restarted = DatabaseRateLimitStore(engine_worker_1, clock=lambda: now[0])
        limiter_restarted = SlidingWindowLimiter(limit=3, window_seconds=60, name="shared_login", store=store_restarted)
        with pytest.raises(RateLimitExceeded):
            limiter_restarted.check("203.0.113.10")

        # After window elapses, requests are permitted again
        now[0] += 61.0
        limiter_restarted.check_and_hit("203.0.113.10")
    finally:
        engine_worker_1.dispose()
        engine_worker_2.dispose()


# ==============================================================================
# Item 17: Safe URL building for Postgres passwords with reserved URI characters
# ==============================================================================
def test_settings_builds_encoded_database_url_with_reserved_password_chars(monkeypatch):
    from sqlalchemy.engine import make_url
    from backend.app.core.config import Settings

    monkeypatch.delenv("DATABASE_URL", raising=False)
    raw_password = "p@ss:w/rd?#%&+[]!=123"
    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="x" * 48,
        POSTGRES_HOST="db",
        POSTGRES_PORT=5432,
        POSTGRES_USER="edwise_user",
        POSTGRES_PASSWORD=raw_password,
        POSTGRES_DB="edwise_db",
    )
    assert cfg.DATABASE_URL.startswith("postgresql+psycopg2://")
    parsed = make_url(cfg.DATABASE_URL)
    assert parsed.host == "db"
    assert parsed.port == 5432
    assert parsed.username == "edwise_user"
    assert parsed.database == "edwise_db"
    assert parsed.password == raw_password


