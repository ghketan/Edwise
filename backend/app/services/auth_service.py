import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from backend.app.core.config import settings
from backend.app.core.demo import DEMO_ALIASES_FOR_STU1001, is_protected_demo_username
from backend.app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
    ValidationError,
)
from backend.app.core.logging import logger
from backend.app.core.security import (
    burn_password_time,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    password_needs_rehash,
    validate_password_policy,
    verify_claim_code,
    verify_password,
)
from backend.app.models.institution import Student
from backend.app.models.user import RefreshSession, User, UserRole
from backend.app.schemas.auth import StudentRegisterRequest, Token
from backend.app.services.audit_service import create_audit_entry

CLAIM_FAILURE_MESSAGE = (
    "The admission number, class or claim code is not valid. "
    "Check the details, or ask your school office for a claim code."
)


def _user_tag(username: Optional[str]) -> str:
    """Short, non-reversible tag so security logs can correlate attempts without storing usernames."""
    return hashlib.sha256((username or "").strip().lower().encode("utf-8")).hexdigest()[:12]


def log_security_event(event: str, ip: Optional[str], username: Optional[str] = None, **extra) -> None:
    parts = [f"event={event}", f"ip={ip or 'unknown'}"]
    if username is not None:
        parts.append(f"user_tag={_user_tag(username)}")
    for key, value in extra.items():
        text = str(value)
        parts.append(f'{key}="{text}"' if any(ch in text for ch in " ,") else f"{key}={text}")
    logger.warning("security " + " ".join(parts))


def authenticate_user(db: Session, username: str, password: str) -> Optional[User]:
    """
    Verify identifier + password and active/verified status (C-05, H-06).
    Accepted identifiers: username (exact, then case-insensitive), account e-mail, student admission
    number. (Matching on Student.contact_email was removed: it is not unique, so siblings sharing a
    parent's address could land on each other's account.) Timing-safe against enumeration.
    """
    clean_username = (username or "").strip()
    if not clean_username:
        burn_password_time(password)
        return None
    lowered = clean_username.lower()

    # 1-4. Single round-trip lookup across exact username, case-insensitive username,
    # account e-mail, and linked student admission number, eagerly loading profiles.
    candidates = (
        db.query(User)
        .outerjoin(Student, Student.user_id == User.id)
        .options(joinedload(User.student_profile), joinedload(User.teacher_profile))
        .filter(
            or_(
                User.username == clean_username,
                func.lower(User.username) == lowered,
                func.lower(User.email) == lowered,
                func.lower(Student.admission_number) == lowered,
            )
        )
        .limit(5)
        .all()
    )

    user = None
    if candidates:
        # Preserve deterministic match precedence: exact username > lower username > email > admission_number
        user = (
            next((u for u in candidates if u.username == clean_username), None)
            or next((u for u in candidates if (u.username or "").lower() == lowered), None)
            or next((u for u in candidates if (u.email or "").lower() == lowered), None)
            or candidates[0]
        )

    # 5. Demo-only alias for the primary demo student
    if not user and settings.DEMO_MODE and lowered in DEMO_ALIASES_FOR_STU1001:
        user = (
            db.query(User)
            .join(Student, Student.user_id == User.id)
            .options(joinedload(User.student_profile), joinedload(User.teacher_profile))
            .filter(Student.admission_number == "STU1001")
            .first()
        )

    if not user:
        burn_password_time(password)  # equalise timing with the wrong-password path
        return None

    if not verify_password(password, user.hashed_password):
        return None

    if not user.is_active or not user.is_verified:
        return None

    # Transparently normalize legacy higher-cost hashes (e.g. $2b$12$) to BCRYPT_ROUNDS on login
    if password_needs_rehash(user.hashed_password):
        try:
            user.hashed_password = get_password_hash(password)
            db.commit()
        except Exception:
            db.rollback()

    return user


def _hash_jti(jti: str) -> str:
    return hashlib.sha256(jti.encode("utf-8")).hexdigest()


def _refresh_expires_at(auth_time: int) -> datetime:
    now = datetime.now(timezone.utc)
    exp = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    hard_stop = datetime.fromtimestamp(int(auth_time), tz=timezone.utc) + timedelta(days=settings.SESSION_MAX_DAYS)
    return min(exp, hard_stop)


def _revoke_user_refresh_sessions(db: Session, user_id: int) -> None:
    now = datetime.now(timezone.utc)
    db.query(RefreshSession).filter(
        RefreshSession.user_id == user_id,
        RefreshSession.revoked_at.is_(None),
    ).update({RefreshSession.revoked_at: now}, synchronize_session=False)


def create_user_tokens(
    db: Session,
    user: User,
    auth_time: Optional[int] = None,
    session_id: Optional[str] = None,
    jti: Optional[str] = None,
    persist_session: bool = True,
) -> Token:
    """
    Generate access + rotating refresh tokens tracked by a per-login RefreshSession (`sid` + hashed `jti`).
    `auth_time` is the unix timestamp of the original login and is preserved across refreshes.
    """
    student_profile = user.student_profile if user.role == UserRole.STUDENT else None
    teacher_profile = user.teacher_profile if user.role == UserRole.TEACHER else None
    student_id = student_profile.id if student_profile else None
    teacher_id = teacher_profile.id if teacher_profile else None

    issued = int(auth_time if auth_time is not None else datetime.now(timezone.utc).timestamp())
    sid = session_id or str(uuid.uuid4())
    refresh_jti = jti or secrets.token_urlsafe(24)

    if persist_session:
        db.add(
            RefreshSession(
                session_id=sid,
                user_id=user.id,
                current_jti_hash=_hash_jti(refresh_jti),
                auth_time=issued,
                expires_at=_refresh_expires_at(issued),
            )
        )
        db.commit()

    base_payload = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role.value,
        "student_id": student_id,
        "teacher_id": teacher_id,
        "tv": user.token_version or 0,
        "staff_mfa": bool(user.mfa_secret and settings.school_mode),
        "auth_time": issued,
        "sid": sid,
    }
    refresh_payload = {**base_payload, "jti": refresh_jti}
    return Token(
        access_token=create_access_token(base_payload),
        refresh_token=create_refresh_token(refresh_payload),
        token_type="bearer",
        role=user.role,
        user_id=user.id,
        username=user.username,
        student_id=student_id,
        teacher_id=teacher_id,
        must_change_password=bool(user.must_change_password),
        student_profile=student_profile,
        teacher_profile=teacher_profile,
    )


def register_student_account(
    db: Session,
    request: StudentRegisterRequest,
    client_ip: Optional[str] = None
) -> bool:
    """
    Roster claim (Contract API-002, R-003). The student must present the one-time claim code the
    school issued with the roster; knowing an admission number alone is no longer enough.

    Returns False for ANY failure to identify the roster row (unknown number, wrong class, wrong or
    missing code, already claimed) so the caller can return one identical response. Errors raised
    after the code has been verified (e-mail already in use, ...) are specific, which is safe: only
    someone holding the real code can reach them.
    """
    admission_number = request.admission_number.strip()
    student = db.query(Student).filter(
        Student.admission_number == admission_number,
        Student.class_id == request.class_id,
        Student.user_id.is_(None),
        Student.is_roster_claimed.is_(False),
    ).first()

    # Always performs one bcrypt comparison, whether or not a student / code exists.
    code_ok = verify_claim_code(request.claim_code, student.claim_code_hash if student else None)
    if not student or not code_ok:
        return False

    if db.query(User).filter(func.lower(User.username) == admission_number.lower()).first():
        raise ConflictError("An account already exists for this admission number. Try signing in, or ask your school office.")

    email_str = str(request.contact_email) if request.contact_email else None
    if email_str and db.query(User).filter(func.lower(User.email) == email_str.lower()).first():
        raise ConflictError("That e-mail address is already used by another account.")

    try:
        user = User(
            username=admission_number,
            email=email_str,
            hashed_password=get_password_hash(request.password),
            role=UserRole.STUDENT,
            is_active=True,
            is_verified=True,  # verified by possession of the one-time claim code
            must_change_password=False,
        )
        db.add(user)
        db.flush()

        student.user_id = user.id
        student.is_roster_claimed = True
        student.claim_code_hash = None  # one-time use
        if email_str:
            student.contact_email = email_str
        if request.contact_phone:
            student.contact_phone = request.contact_phone

        create_audit_entry(
            db=db,
            user_id=user.id,
            action="student.registered",
            entity_name="student",
            entity_id=student.id,
            old_values={"is_roster_claimed": False, "user_id": None},
            new_values={"is_roster_claimed": True, "user_id": user.id},
            reason="Student roster claim with one-time claim code",
            ip_address=client_ip,
        )
        db.commit()
    except ValueError as e:
        db.rollback()
        raise ValidationError(str(e))
    except IntegrityError:
        db.rollback()
        logger.warning("IntegrityError during student registration; rolled back")
        raise ConflictError("Registration could not be completed. Please try again or contact your school office.")
    return True


def refresh_user_token(db: Session, refresh_token_str: str) -> Token:
    """
    Validate a refresh token, atomically rotate the per-session refresh token (one-time use),
    and revoke the entire session family if a consumed token is replayed.
    """
    try:
        payload = decode_token(refresh_token_str)
        if payload.get("type") != "refresh":
            raise ValueError("wrong token type")
        user_id = int(payload.get("sub"))
        token_version = int(payload.get("tv", 0))
        issued = int(payload.get("auth_time") or payload.get("iat"))
        sid = payload.get("sid")
        jti = payload.get("jti")
        if not sid or not jti:
            raise ValueError("missing session claims")
    except Exception:
        raise UnauthorizedError("Invalid or expired refresh token")

    user = (
        db.query(User)
        .options(joinedload(User.student_profile), joinedload(User.teacher_profile))
        .filter(
            User.id == user_id,
            User.is_active.is_(True),
            User.is_verified.is_(True),
        )
        .first()
    )
    if not user:
        raise UnauthorizedError("Invalid or expired refresh token")
    if settings.school_mode and user.role != UserRole.STUDENT and (
        not user.mfa_secret or payload.get("staff_mfa") is not True
    ):
        raise UnauthorizedError("Staff sign-in required")
    if token_version != (user.token_version or 0):
        raise UnauthorizedError("Session expired. Please sign in again.")

    now = datetime.now(timezone.utc)
    age_days = (now.timestamp() - issued) / 86400
    if age_days > settings.SESSION_MAX_DAYS:
        raise UnauthorizedError("Session expired. Please sign in again.")

    session_row = (
        db.query(RefreshSession)
        .filter(
            RefreshSession.session_id == sid,
            RefreshSession.user_id == user.id,
        )
        .first()
    )
    if not session_row or session_row.revoked_at is not None:
        raise UnauthorizedError("Session expired. Please sign in again.")

    old_jti_hash = _hash_jti(jti)
    new_jti = secrets.token_urlsafe(24)
    new_jti_hash = _hash_jti(new_jti)
    new_expires_at = _refresh_expires_at(issued)

    updated = (
        db.query(RefreshSession)
        .filter(
            RefreshSession.session_id == sid,
            RefreshSession.user_id == user.id,
            RefreshSession.current_jti_hash == old_jti_hash,
            RefreshSession.revoked_at.is_(None),
        )
        .update(
            {
                RefreshSession.current_jti_hash: new_jti_hash,
                RefreshSession.version: RefreshSession.version + 1,
                RefreshSession.expires_at: new_expires_at,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        # Refresh token reuse or concurrent replay detected: revoke the whole session family.
        db.query(RefreshSession).filter(
            RefreshSession.session_id == sid,
            RefreshSession.user_id == user.id,
            RefreshSession.revoked_at.is_(None),
        ).update({RefreshSession.revoked_at: now}, synchronize_session=False)
        db.commit()
        raise UnauthorizedError("Session expired. Please sign in again.")

    db.commit()
    return create_user_tokens(
        db,
        user,
        auth_time=issued,
        session_id=sid,
        jti=new_jti,
        persist_session=False,
    )


def change_password(
    db: Session,
    user: User,
    current_password: str,
    new_password: str,
    client_ip: Optional[str] = None,
) -> Token:
    """Change the caller's own password; revokes every other session and returns a fresh token pair."""
    if is_protected_demo_username(user.username):
        raise ForbiddenError("The shared demo accounts cannot change their password.")
    if not verify_password(current_password, user.hashed_password):
        raise BadRequestError("Current password is incorrect")
    try:
        validate_password_policy(new_password)
    except ValueError as e:
        raise ValidationError(str(e))
    if new_password == current_password:
        raise ValidationError("The new password must be different from the current one")

    user.hashed_password = get_password_hash(new_password)
    user.must_change_password = False
    user.token_version = (user.token_version or 0) + 1
    _revoke_user_refresh_sessions(db, user.id)
    create_audit_entry(
        db=db,
        user_id=user.id,
        action="user.password_changed",
        entity_name="user",
        entity_id=user.id,
        reason="User changed own password",
        ip_address=client_ip,
    )
    db.commit()
    db.refresh(user)
    return create_user_tokens(db, user)


def logout_user(db: Session, user: User, client_ip: Optional[str] = None) -> None:
    """Revoke all of the user's tokens (every device). Shared demo accounts are exempt."""
    if is_protected_demo_username(user.username):
        return
    user.token_version = (user.token_version or 0) + 1
    _revoke_user_refresh_sessions(db, user.id)
    create_audit_entry(
        db=db,
        user_id=user.id,
        action="auth.logout",
        entity_name="user",
        entity_id=user.id,
        reason="User signed out; outstanding tokens revoked",
        ip_address=client_ip,
    )
    db.commit()
