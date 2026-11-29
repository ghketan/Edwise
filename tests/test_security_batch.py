"""
Integration tests for the identity / deploy hardening patches.

Run from the repository root with the backend requirements installed:

    python -m pytest tests -q

They use a throw-away SQLite file (never your real database). These tests were written against the patched
code but could not be executed in the environment where the patches were prepared (FastAPI/SQLAlchemy were not
installable there), so treat a first failure as "needs a look", not necessarily as a product bug.
"""
import datetime
import os

# Must be set BEFORE the app is imported: settings and the DB engine are created at import time.
os.environ["ENVIRONMENT"] = "development"
os.environ["DATABASE_URL"] = "sqlite:///./test_security.db"
os.environ["SECRET_KEY"] = "test-only-" + "k" * 48
os.environ["DEMO_MODE"] = "false"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.core.config import Settings, settings  # noqa: E402
from backend.app.core.database import Base, SessionLocal, engine  # noqa: E402
from backend.app.core.rate_limit import reset_all_limiters  # noqa: E402
from backend.app.core.security import (  # noqa: E402
    create_refresh_token,
    generate_claim_code,
    get_password_hash,
    hash_claim_code,
)
from backend.app.main import app  # noqa: E402
from backend.app.models.institution import AcademicSession, Class, Student  # noqa: E402
from backend.app.models.user import User, UserRole  # noqa: E402

API = "/api/v1"
PW = "Sup3r-secret-pw"


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as c:  # runs the lifespan (create_all + schema upgrades)
        yield c
    engine.dispose()
    try:
        os.remove("test_security.db")
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _fresh_limits():
    reset_all_limiters()


def make_user(username, password=PW, role=UserRole.TEACHER, must_change=False):
    db = SessionLocal()
    try:
        u = User(
            username=username,
            hashed_password=get_password_hash(password),
            role=role,
            is_active=True,
            is_verified=True,
            must_change_password=must_change,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id
    finally:
        db.close()


def login(client, username, password=PW):
    return client.post(f"{API}/auth/login", json={"username": username, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def make_class(name="Grade 10"):
    db = SessionLocal()
    try:
        today = datetime.date.today()
        sess = AcademicSession(name=f"S-{name}-{os.urandom(3).hex()}", start_date=today,
                               end_date=today + datetime.timedelta(days=300), is_active=True)
        db.add(sess)
        db.flush()
        cls = Class(name=name, session_id=sess.id)
        db.add(cls)
        db.commit()
        return cls.id
    finally:
        db.close()


def make_roster_student(adm, class_id, code):
    db = SessionLocal()
    try:
        db.add(Student(admission_number=adm, full_name=f"Student {adm}", class_id=class_id,
                       is_roster_claimed=False, claim_code_hash=hash_claim_code(code)))
        db.commit()
    finally:
        db.close()


# ----------------------------------------------------------------------------- config

def test_production_refuses_weak_or_default_settings():
    good = "x7Kq-" + "a" * 40
    pg = "postgresql+psycopg2://u:p@h/db"
    for kwargs in (
        dict(ENVIRONMENT="production", SECRET_KEY="", DATABASE_URL=pg),
        dict(ENVIRONMENT="production", SECRET_KEY="short", DATABASE_URL=pg),
        dict(ENVIRONMENT="production", SECRET_KEY=good),  # SQLite default DATABASE_URL
        dict(ENVIRONMENT="production", SECRET_KEY="edwise_super_secure_production_secret_key_12345", DATABASE_URL=pg),
    ):
        with pytest.raises(ValueError):
            Settings(**kwargs)
    Settings(ENVIRONMENT="production", SECRET_KEY=good, DATABASE_URL=pg)  # the valid combination


# ----------------------------------------------------------------------------- headers / CORS / size

def test_health_is_minimal_and_security_headers_present(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "no-store" in client.get(f"{API}/institution/classes").headers.get("cache-control", "")


@pytest.mark.parametrize("origin,allowed", [
    ("https://edwise-c2g.pages.dev", True),
    ("https://abc123.edwise-c2g.pages.dev", True),
    ("http://localhost:5173", True),
    ("https://evil.pages.dev", False),
    ("https://edwise-c2g.pages.dev.evil.com", False),
])
def test_cors_origin_matrix(client, origin, allowed):
    r = client.options(f"{API}/auth/login", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    got = r.headers.get("access-control-allow-origin")
    assert (got == origin) if allowed else (got is None)


def test_oversized_request_body_is_rejected_early(client):
    r = client.post(f"{API}/auth/login", content=b"x" * (settings.MAX_REQUEST_BYTES + 1),
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 413


# ----------------------------------------------------------------------------- login, lockout, revocation

def test_login_ok_then_lockout_after_repeated_failures(client):
    make_user("lock_user")
    assert login(client, "lock_user").status_code == 200
    for _ in range(5):
        assert login(client, "lock_user", "wrong-password").status_code == 401
    blocked = login(client, "lock_user")  # even the right password is refused during the lock-out
    assert blocked.status_code == 429 and "retry-after" in blocked.headers


def test_logout_revokes_access_and_refresh_tokens(client):
    make_user("logout_user")
    tok = login(client, "logout_user").json()
    assert client.get(f"{API}/auth/me", headers=bearer(tok["access_token"])).status_code == 200
    assert client.post(f"{API}/auth/logout", headers=bearer(tok["access_token"])).status_code == 200
    assert client.get(f"{API}/auth/me", headers=bearer(tok["access_token"])).status_code == 401
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": tok["refresh_token"]}).status_code == 401


def test_refresh_rotates_and_respects_absolute_session_cap(client):
    uid = make_user("refresh_user")
    tok = login(client, "refresh_user").json()
    ok = client.post(f"{API}/auth/refresh", json={"refresh_token": tok["refresh_token"]})
    assert ok.status_code == 200
    # A session that began longer ago than SESSION_MAX_DAYS can no longer be refreshed.
    old_start = int((datetime.datetime.now(datetime.timezone.utc)
                     - datetime.timedelta(days=settings.SESSION_MAX_DAYS + 1)).timestamp())
    stale = create_refresh_token({"sub": str(uid), "tv": 0, "auth_time": old_start})
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": stale}).status_code == 401


def test_access_token_cannot_be_used_as_refresh_token(client):
    make_user("type_user")
    tok = login(client, "type_user").json()
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": tok["access_token"]}).status_code == 401


# ----------------------------------------------------------------------------- password change

def test_forced_password_change_flow(client):
    make_user("fresh_teacher", password="Temp-Passw0rd", must_change=True)
    tok = login(client, "fresh_teacher", "Temp-Passw0rd").json()
    assert tok["must_change_password"] is True
    h = bearer(tok["access_token"])

    blocked = client.get(f"{API}/institution/sessions", headers=h)
    assert blocked.status_code == 403 and blocked.json()["detail"] == "password_change_required"
    assert client.get(f"{API}/auth/me", headers=h).status_code == 200  # still allowed

    wrong = client.post(f"{API}/auth/change-password", headers=h,
                        json={"current_password": "not-it", "new_password": "Brand-new-pw1"})
    assert wrong.status_code == 400
    assert client.post(f"{API}/auth/change-password", headers=h,
                       json={"current_password": "Temp-Passw0rd", "new_password": "short"}).status_code == 422

    done = client.post(f"{API}/auth/change-password", headers=h,
                       json={"current_password": "Temp-Passw0rd", "new_password": "Brand-new-pw1"})
    assert done.status_code == 200 and done.json()["must_change_password"] is False
    assert client.get(f"{API}/auth/me", headers=h).status_code == 401  # old session revoked
    new_h = bearer(done.json()["access_token"])
    assert client.get(f"{API}/institution/sessions", headers=new_h).status_code == 200
    assert login(client, "fresh_teacher", "Temp-Passw0rd").status_code == 401
    assert login(client, "fresh_teacher", "Brand-new-pw1").status_code == 200


def test_password_longer_than_72_bytes_is_rejected_with_422(client):
    make_user("bytes_user")
    h = bearer(login(client, "bytes_user").json()["access_token"])
    r = client.post(f"{API}/auth/change-password", headers=h,
                    json={"current_password": PW, "new_password": "ক" * 30})  # 30 characters = 90 bytes
    assert r.status_code == 422


# ----------------------------------------------------------------------------- admin guard rails

def test_admin_cannot_deactivate_self_and_reset_revokes_sessions(client):
    admin_id = make_user("guard_admin", role=UserRole.ADMINISTRATOR)
    teacher_id = make_user("guard_teacher")
    admin_h = bearer(login(client, "guard_admin").json()["access_token"])
    teacher_tok = login(client, "guard_teacher").json()

    assert client.put(f"{API}/users/{admin_id}", headers=admin_h, json={"is_active": False}).status_code == 403

    r = client.put(f"{API}/users/{teacher_id}", headers=admin_h, json={"password": "Reset-by-admin1"})
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    assert client.get(f"{API}/auth/me", headers=bearer(teacher_tok["access_token"])).status_code == 401


def test_non_admin_cannot_use_admin_endpoints(client):
    make_user("plain_teacher")
    h = bearer(login(client, "plain_teacher").json()["access_token"])
    assert client.get(f"{API}/users", headers=h).status_code == 403
    assert client.post(f"{API}/institution/roster/import", headers=h, json={"students": []}).status_code == 403
    assert client.post(f"{API}/institution/roster/claim-codes", headers=h, json={"class_id": 1}).status_code == 403


def test_admin_created_teacher_gets_random_one_time_password(client):
    make_user("creator_admin", role=UserRole.ADMINISTRATOR)
    h = bearer(login(client, "creator_admin").json()["access_token"])
    r = client.post(f"{API}/institution/teachers", headers=h,
                    json={"employee_id": "T900", "full_name": "New Teacher", "create_user_account": True})
    assert r.status_code == 200
    generated = r.json()["initial_password"]
    assert generated and generated != "Teacher@123" and len(generated) >= 10
    first = login(client, "T900", generated)
    assert first.status_code == 200 and first.json()["must_change_password"] is True


# ----------------------------------------------------------------------------- roster claim codes


def claim(client, adm, class_id, code, password="Student-pw-123"):
    return client.post(f"{API}/auth/register-student", json={
        "admission_number": adm, "class_id": class_id, "claim_code": code, "password": password})


def test_claim_requires_the_correct_one_time_code(client):
    class_id = make_class("Grade 7")
    code = generate_claim_code()
    make_roster_student("CLM001", class_id, code)

    wrong_code = claim(client, "CLM001", class_id, "AAAA-BBBB-CCCC")
    wrong_class = claim(client, "CLM001", class_id + 999, code)
    unknown = claim(client, "NOPE999", class_id, code)
    assert wrong_code.status_code == wrong_class.status_code == unknown.status_code == 400
    assert wrong_code.json() == wrong_class.json() == unknown.json()  # identical: no enumeration signal

    ok = claim(client, "CLM001", class_id, code.lower())  # case/dash-insensitive
    assert ok.status_code == 201 and ok.json()["status"] == "activated"
    assert claim(client, "CLM001", class_id, code).status_code == 400  # single use
    assert login(client, "CLM001", "Student-pw-123").status_code == 200

    db = SessionLocal()
    try:
        assert db.query(Student).filter(Student.admission_number == "CLM001").first().claim_code_hash is None
    finally:
        db.close()


def test_claim_guessing_is_rate_limited(client):
    class_id = make_class("Grade 8")
    make_roster_student("CLM002", class_id, generate_claim_code())
    statuses = [claim(client, "CLM002", class_id, "ZZZZ-ZZZZ-ZZZZ").status_code for _ in range(7)]
    assert statuses[:5] == [400] * 5 and statuses[-1] == 429


def test_roster_import_returns_codes_once_and_reissue_replaces_them(client):
    class_id = make_class("Grade 9")
    make_user("roster_admin", role=UserRole.ADMINISTRATOR)
    h = bearer(login(client, "roster_admin").json()["access_token"])

    imp = client.post(f"{API}/institution/roster/import", headers=h, json={"students": [
        {"admission_number": "IMP001", "full_name": "Imported One", "class_id": class_id},
        {"admission_number": "IMP001", "full_name": "Duplicate", "class_id": class_id},
        {"admission_number": "IMP002", "full_name": "Bad Class", "class_id": class_id + 999},
    ]})
    body = imp.json()
    assert imp.status_code == 200 and body["imported"] == 1 and body["skipped"] == 1 and len(body["errors"]) == 1
    first_code = body["claim_codes"][0]["claim_code"]

    re = client.post(f"{API}/institution/roster/claim-codes", headers=h, json={"class_id": class_id})
    new_code = re.json()["claim_codes"][0]["claim_code"]
    assert new_code != first_code
    assert claim(client, "IMP001", class_id, first_code).status_code == 400   # old code no longer works
    assert claim(client, "IMP001", class_id, new_code).status_code == 201
