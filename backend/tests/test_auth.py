import pytest
from backend.app.core.security import generate_claim_code, hash_claim_code
from backend.app.models.user import User, UserRole
from backend.tests.conftest import make_token


def test_login_success(client, test_data):
    response = client.post("/api/v1/auth/login", json={
        "username": "test_admin",
        "password": "password123"
    })
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["role"] == "ADMINISTRATOR"
    assert data["username"] == "test_admin"


def test_login_invalid_password(client, test_data):
    response = client.post("/api/v1/auth/login", json={
        "username": "test_admin",
        "password": "wrong_password"
    })
    assert response.status_code == 401
    assert "detail" in response.json()


def test_login_inactive_user(client, db, test_data):
    user = test_data["user_student_1"]
    user.is_active = False
    db.commit()

    response = client.post("/api/v1/auth/login", json={
        "username": "STU001",
        "password": "password123"
    })
    assert response.status_code == 401


def test_student_registration_claim_roster_success(client, db, test_data):
    """
    T-006: Student registers with unclaimed admission number and valid one-time claim code.
    """
    unclaimed = test_data["student_unclaimed"]
    claim_code = generate_claim_code()
    unclaimed.claim_code_hash = hash_claim_code(claim_code)
    db.commit()

    req = {
        "admission_number": unclaimed.admission_number,
        "class_id": unclaimed.class_id,
        "claim_code": claim_code,
        "password": "NewStudent@123",
        "contact_email": "new.student@school.internal"
    }

    response = client.post("/api/v1/auth/register-student", json=req)
    assert response.status_code == 201
    assert response.json()["status"] == "activated"

    # Claim code is single-use
    reuse = client.post("/api/v1/auth/register-student", json=req)
    assert reuse.status_code == 400

    # Now verify the student can log in with new password
    login_resp = client.post("/api/v1/auth/login", json={
        "username": unclaimed.admission_number,
        "password": "NewStudent@123"
    })
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "STUDENT"


def test_student_registration_enumeration_defense(client, db, test_data):
    """
    T-006: Unknown admission number, wrong class, wrong code, and already claimed
    all yield identical 400 responses so attacker cannot enumerate valid admission numbers.
    """
    unclaimed = test_data["student_unclaimed"]
    claim_code = generate_claim_code()
    unclaimed.claim_code_hash = hash_claim_code(claim_code)
    db.commit()

    # 1. Unknown admission number
    resp_unknown = client.post("/api/v1/auth/register-student", json={
        "admission_number": "STU_DOES_NOT_EXIST",
        "class_id": test_data["class_1"].id,
        "claim_code": claim_code,
        "password": "password123"
    })
    assert resp_unknown.status_code == 400

    # 2. Wrong class ID for existing student
    resp_wrong_class = client.post("/api/v1/auth/register-student", json={
        "admission_number": unclaimed.admission_number,
        "class_id": test_data["class_2"].id,  # wrong class
        "claim_code": claim_code,
        "password": "password123"
    })
    assert resp_wrong_class.status_code == 400

    # 3. Already claimed student
    resp_claimed = client.post("/api/v1/auth/register-student", json={
        "admission_number": "STU001",
        "class_id": test_data["class_1"].id,
        "claim_code": claim_code,
        "password": "password123"
    })
    assert resp_claimed.status_code == 400

    assert resp_unknown.json() == resp_wrong_class.json() == resp_claimed.json()


def test_password_exceeding_72_bytes_rejected(client, test_data):
    """
    H-05: Bcrypt truncates or crashes at >72 bytes.
    - Login rejects >72-byte passwords (ASCII and multibyte UTF-8) with uniform 401 without crashing.
    - Password-setting endpoints reject >72-byte passwords (ASCII and multibyte UTF-8) with 422.
    """
    long_ascii = "A" * 75
    long_multibyte = "ক" * 30  # 30 chars = 90 UTF-8 bytes

    resp_login_ascii = client.post("/api/v1/auth/login", json={
        "username": "test_admin",
        "password": long_ascii
    })
    assert resp_login_ascii.status_code == 401

    resp_login_utf8 = client.post("/api/v1/auth/login", json={
        "username": "test_admin",
        "password": long_multibyte
    })
    assert resp_login_utf8.status_code == 401

    headers = {"Authorization": f"Bearer {make_token(test_data['user_student_1'], student_id=test_data['student_1'].id)}"}
    resp_change_ascii = client.post("/api/v1/auth/change-password", json={
        "current_password": "password123",
        "new_password": long_ascii
    }, headers=headers)
    assert resp_change_ascii.status_code == 422

    resp_change_utf8 = client.post("/api/v1/auth/change-password", json={
        "current_password": "password123",
        "new_password": long_multibyte
    }, headers=headers)
    assert resp_change_utf8.status_code == 422

    resp_reg_utf8 = client.post("/api/v1/auth/register-student", json={
        "admission_number": test_data["student_unclaimed"].admission_number,
        "class_id": test_data["class_1"].id,
        "claim_code": "AAAA-BBBB-CCCC",
        "password": long_multibyte
    })
    assert resp_reg_utf8.status_code == 422


def test_unverified_user_cannot_login(client, db, test_data):
    """
    C-05: Unverified user cannot log in.
    """
    user = test_data["user_student_2"]
    user.is_verified = False
    db.commit()

    resp = client.post("/api/v1/auth/login", json={
        "username": "STU002",
        "password": "password123"
    })
    assert resp.status_code == 401



