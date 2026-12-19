"""Create disposable synthetic fixtures in a fresh hosted Edwise staging database."""

import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import secrets

from cryptography.fernet import Fernet
import httpx
import pyotp
from sqlalchemy import text

from backend.app.core.config import school_today, settings
from backend.app.core.database import SessionLocal, engine
from backend.app.core.security import get_password_hash
from backend.app.models.academics import Exam
from backend.app.models.institution import (
    AcademicSession, Class, ClassSubject, ClassSubjectTeacher, Enrollment, Student, Subject, Teacher,
)
from backend.app.models.user import User, UserRole
from ops.hosted.run_load import CLASS_SIZE, ROUNDS
from ops.hosted.verify_https import https_origin, verify


def seed(db, api_origin):
    today = school_today()
    accounts = []
    cipher = Fernet(settings.MFA_ENCRYPTION_KEY.encode())
    password = secrets.token_urlsafe(32)
    password_hash = get_password_hash(password)
    session = AcademicSession(name="Synthetic Staging Session", start_date=today - timedelta(days=30),
                              end_date=today + timedelta(days=30), is_active=True)
    subject = Subject(name="Mathematics", code="STAGE-MATH")
    db.add_all([session, subject])
    db.flush()
    for item in range(18):
        otp = pyotp.random_base32()
        username = f"staging_teacher_{item+1:02}"
        user = User(username=username, role=UserRole.TEACHER, is_verified=True, is_active=True,
                    hashed_password=password_hash, mfa_secret=cipher.encrypt(otp.encode()).decode())
        group = Class(session_id=session.id, name=f"Synthetic Class {item+1:02}")
        teacher = Teacher(employee_id=f"SYN-T{item+1:02}", full_name=f"Synthetic Teacher {item+1:02}", user=user)
        db.add_all([teacher, group])
        db.flush()
        db.add_all([ClassSubjectTeacher(session_id=session.id, class_id=group.id, subject_id=subject.id,
                                       teacher_id=teacher.id),
                    ClassSubject(class_id=group.id, subject_id=subject.id)])
        pupils = [Student(admission_number=f"SYN{item+1:02}{i+1:02}",
                          full_name=f"Synthetic Pupil {item+1:02}-{i+1:02}", class_id=group.id)
                  for i in range(CLASS_SIZE)]
        exams = [Exam(name=f"Synthetic Assessment {i+1:02}", session_id=session.id,
                      class_id=group.id, subject_id=subject.id, date=today, max_marks=100)
                 for i in range(ROUNDS * 2)]
        db.add_all(pupils + exams)
        db.flush()
        db.add_all(Enrollment(student_id=pupil.id, session_id=session.id, class_id=group.id)
                   for pupil in pupils)
        accounts.append(dict(username=username, otp=otp, class_id=group.id,
                             pupils=[(p.id, p.admission_number) for p in pupils],
                             exams=[e.id for e in exams]))
        if item == 0:
            student_pw = secrets.token_urlsafe(24)
            pupils[0].user = User(username=pupils[0].admission_number, role=UserRole.STUDENT,
                                  is_verified=True, is_active=True, hashed_password=get_password_hash(student_pw))
            student_login = {"username": pupils[0].admission_number, "password": student_pw}
    otp = pyotp.random_base32()
    recovery_pw = secrets.token_urlsafe(28)
    recovery = User(username="staging_rehearsal_admin", role=UserRole.ADMINISTRATOR,
                    is_verified=True, is_active=True, hashed_password=get_password_hash(recovery_pw),
                    mfa_secret=cipher.encrypt(otp.encode()).decode())
    db.add(recovery)
    fixture = dict(session_id=session.id, subject_id=subject.id, password=password,
                   staff=accounts, student=student_login,
                   recovery_admin={"username": recovery.username, "password": recovery_pw, "otp": otp},
                   api_origin=api_origin,
                   date=today.isoformat())
    return fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--database", default="edwise_staging")
    parser.add_argument("--school", default="Edwise Synthetic Staging")
    parser.add_argument("--fixture", type=Path, required=True, help="New file in a private directory outside the repository")
    args = parser.parse_args()
    try:
        api_origin = https_origin(args.api)
        fixture_path = args.fixture.resolve()
        if fixture_path.is_relative_to(Path(__file__).resolve().parents[2]):
            raise ValueError("Store the credential fixture outside the repository.")
        if fixture_path.exists() or not fixture_path.parent.is_dir():
            raise ValueError("Choose a new fixture file in an existing protected directory.")
        url = engine.url
        if (not settings.school_mode or settings.SCHOOL_NAME != args.school or url.get_backend_name() != "postgresql"
                or url.database != args.database or url.query.get("sslmode") != "verify-full"):
            raise ValueError("Check the school-mode identity, staging database name, and strict database TLS.")
        with httpx.Client(timeout=20, trust_env=False) as client:
            verify(client, args.frontend, api_origin, args.school)
        with SessionLocal() as db:
            # Protect against concurrent attempts to seed the same empty database.
            db.execute(text("SELECT pg_advisory_xact_lock(1338860319)"))
            if db.scalar(text("SELECT current_database()")) != args.database:
                raise RuntimeError("The connected database does not match the requested staging name.")
            if any(db.query(model).first() is not None for model in (User, AcademicSession, Class, Student, Subject)):
                raise RuntimeError("Fixture seed requires a new staging database with no school records or users.")
            fixture = seed(db, api_origin)
            fd = os.open(fixture_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump(fixture, output, indent=2)
                db.commit()
            except Exception:
                fixture_path.unlink(missing_ok=True)
                raise
        print("Created 18 synthetic classes of 30 students and a protected sign-in fixture.")
    except (ValueError, OSError, httpx.HTTPError, RuntimeError) as exc:
        parser.exit(1, f"Staging seed stopped: {exc}\n")


if __name__ == "__main__":
    main()
