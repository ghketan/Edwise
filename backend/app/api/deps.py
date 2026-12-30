from typing import List, Optional
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session, joinedload
from backend.app.core.config import settings
from backend.app.core.database import get_db
from backend.app.core.exceptions import ForbiddenError, NotFoundError, UnauthorizedError
from backend.app.core.logging import request_id_ctx, user_id_ctx
from backend.app.core.rate_limit import SlidingWindowLimiter, extract_client_ip
from backend.app.core.scope import TeacherScope
from backend.app.core.security import decode_token
from backend.app.models.institution import AcademicSession, ClassSubjectTeacher, Enrollment, Student, Teacher
from backend.app.models.user import User, UserRole

security = HTTPBearer(auto_error=False)

# Endpoints a user may still call while a password change is pending.
PASSWORD_CHANGE_EXEMPT_SUFFIXES = ("/auth/change-password", "/auth/me", "/auth/logout")


def get_client_ip(request: Request) -> str:
    """Client IP honouring TRUSTED_PROXY_HOPS (see core/rate_limit.extract_client_ip)."""
    return extract_client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
        settings.TRUSTED_PROXY_HOPS,
    )


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: Session = Depends(get_db)
) -> User:
    """
    Validates JWT token and fetches user from database.
    Enforces that user is both active and verified (C-05).
    Injects user_id into logging context and request state (H-01).
    """
    if not credentials or not credentials.credentials:
        raise UnauthorizedError("Authentication token is missing")

    token = credentials.credentials
    try:
        payload = decode_token(token)
    except Exception:
        raise UnauthorizedError("Invalid or expired token")

    if payload.get("type") != "access":
        raise UnauthorizedError("Invalid token type: access token required")

    user_id_str = payload.get("sub")
    if not user_id_str:
        raise UnauthorizedError("Token missing user subject")

    try:
        user_id = int(user_id_str)
    except (ValueError, TypeError):
        raise UnauthorizedError("Invalid user subject format")

    user = (
        db.query(User)
        .options(joinedload(User.student_profile), joinedload(User.teacher_profile))
        .filter(User.id == user_id)
        .first()
    )
    if not user:
        raise UnauthorizedError("User does not exist")
    if not user.is_active:
        raise UnauthorizedError("User account is inactive")
    if not user.is_verified:
        raise UnauthorizedError("User account is unverified")

    # Server-side revocation: tokens issued before the last logout / password change carry an
    # older version. Tokens minted before this field existed have no 'tv' claim and count as 0.
    try:
        token_version = int(payload.get("tv", 0))
    except (TypeError, ValueError):
        raise UnauthorizedError("Invalid or expired token")
    if token_version != (user.token_version or 0):
        raise UnauthorizedError("Session expired. Please sign in again.")

    if settings.school_mode and user.role != UserRole.STUDENT and (
        not user.mfa_secret or payload.get("staff_mfa") is not True
    ):
        raise UnauthorizedError("Staff sign-in required")
    if user.must_change_password and not request.url.path.endswith(PASSWORD_CHANGE_EXEMPT_SUFFIXES):
        raise ForbiddenError("password_change_required")

    # Set contextvar and request state for structured logging (D-014, H-01)
    user_id_ctx.set(user.id)
    request.state.user_id = user.id
    return user


def require_roles(*allowed_roles: UserRole):
    """
    Role-based access control dependency (R-001, D-004).
    Server-enforces role boundaries.
    """
    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise ForbiddenError("You do not have permission to perform this action")
        return current_user
    return role_checker


require_admin = require_roles(UserRole.ADMINISTRATOR)
require_teacher = require_roles(UserRole.TEACHER)
require_teacher_or_admin = require_roles(UserRole.TEACHER, UserRole.ADMINISTRATOR)
require_student = require_roles(UserRole.STUDENT)
require_classroom_account = require_roles(UserRole.STUDENT, UserRole.TEACHER, UserRole.ADMINISTRATOR)
require_support_staff = require_roles(UserRole.TEACHER, UserRole.COORDINATOR, UserRole.ADMINISTRATOR)
require_support_lead = require_roles(UserRole.COORDINATOR, UserRole.ADMINISTRATOR)
require_coordinator = require_roles(UserRole.COORDINATOR)


def limit_per_user(limiter: SlidingWindowLimiter):
    """
    Route dependency: counts one call against the signed-in user's budget and answers HTTP 429 (with Retry-After)
    once it is used up. Use as  dependencies=[Depends(limit_per_user(UPLOADS_PER_USER))]  on a route. The user lookup
    is shared with the route's own get_current_user dependency (FastAPI resolves it once per request).
    """
    def _limit(current_user: User = Depends(get_current_user)) -> None:
        limiter.check_and_hit(str(current_user.id))
    return _limit


def get_active_session_id(db: Session) -> Optional[int]:
    row = db.query(AcademicSession.id).filter(AcademicSession.is_active.is_(True)).first()
    return row[0] if row else None


def load_teacher_scope(db: Session, user: User, session_id: Optional[int] = None) -> TeacherScope:
    """
    What this user may see in one academic session (see core/scope.py for the rules).
    session_id=None means the active session; if there is no active session all sessions count.
    """
    if user.role == UserRole.ADMINISTRATOR:
        return TeacherScope.admin()
    if user.role != UserRole.TEACHER or not user.teacher_profile:
        return TeacherScope.from_rows([])
    effective_session = session_id or get_active_session_id(db)
    query = db.query(
        ClassSubjectTeacher.class_id, ClassSubjectTeacher.subject_id, ClassSubjectTeacher.section_id
    ).filter(ClassSubjectTeacher.teacher_id == user.teacher_profile.id)
    if effective_session:
        query = query.filter(ClassSubjectTeacher.session_id == effective_session)
    return TeacherScope.from_rows([(c, sub, sec) for c, sub, sec in query.all()])


def teacher_student_subject_ids(
    db: Session, user: User, student_id: int, session_id: Optional[int] = None
) -> Optional[set]:
    """
    Subjects whose data this user may see for one student. None = every subject (administrators).
    A teacher gets only the subjects they teach to that student's class and section.
    """
    if user.role == UserRole.ADMINISTRATOR:
        return None
    effective_session = session_id or get_active_session_id(db)
    class_id, section_id = get_student_class_section(db, student_id, effective_session)
    return load_teacher_scope(db, user, session_id).subjects_for_student(class_id, section_id)


def filter_students_for_teacher(
    db: Session, user: User, students: list, session_id: Optional[int] = None
) -> list:
    """Keep only students the teacher teaches (their class AND section); administrators see all."""
    scope = load_teacher_scope(db, user, session_id)
    if scope.unrestricted or not students:
        return students
    effective_session = session_id or get_active_session_id(db)
    enrollments = {}
    if effective_session:
        for e in db.query(Enrollment).filter(
            Enrollment.session_id == effective_session,
            Enrollment.student_id.in_([st.id for st in students]),
        ).all():
            enrollments[e.student_id] = e
    visible = []
    for st in students:
        e = enrollments.get(st.id)
        class_id = e.class_id if e else st.class_id
        section_id = e.section_id if e and e.section_id is not None else st.section_id
        if scope.covers_student(class_id, section_id):
            visible.append(st)
    return visible


def student_ids_in_sections(
    db: Session, class_id: int, section_ids: Optional[set], session_id: Optional[int] = None
) -> Optional[set]:
    """
    Ids of the students sitting in the given sections of a class for a session.
    section_ids=None means "all sections" and returns None (no restriction needed).
    Students without an enrollment row for the session are placed by their own class/section.
    """
    if section_ids is None:
        return None
    if not section_ids:
        return set()
    effective_session = session_id or get_active_session_id(db)
    ids = set()
    enrolled_any = set()
    if effective_session:
        enrollments = db.query(Enrollment).filter(Enrollment.session_id == effective_session).all()
        fallback_ids = [e.student_id for e in enrollments if e.class_id == class_id and e.section_id is None]
        student_section_map = {}
        if fallback_ids:
            for st_id, st_sec in db.query(Student.id, Student.section_id).filter(Student.id.in_(fallback_ids)).all():
                student_section_map[st_id] = st_sec
        for e in enrollments:
            enrolled_any.add(e.student_id)
            eff_section = e.section_id if e.section_id is not None else student_section_map.get(e.student_id)
            if e.class_id == class_id and eff_section in section_ids:
                ids.add(e.student_id)
    for st in db.query(Student).filter(Student.class_id == class_id, Student.section_id.in_(list(section_ids))).all():
        if st.id not in enrolled_any:
            ids.add(st.id)
    return ids


def teacher_class_limits(db: Session, user: User, class_id: int, session_id: Optional[int] = None):
    """
    (subject ids, student ids) a user may see in a class. Both None for administrators = unrestricted.
    A teacher gets the subjects they teach in that class and the students in the sections they teach.
    """
    scope = load_teacher_scope(db, user, session_id)
    return (
        scope.subjects_for_class(class_id),
        student_ids_in_sections(db, class_id, scope.sections_for_class(class_id), session_id),
    )


def check_teacher_scope(
    db: Session,
    user: User,
    class_id: int,
    subject_id: int,
    session_id: int,
    section_id: Optional[int] = None
) -> bool:
    """
    Object-level authorization scoping for teachers (D-004, R-004, M-01).
    Validates subject, class, and section assignments.
    Returns 404 on out-of-scope access to prevent ID enumeration.
    """
    if user.role == UserRole.ADMINISTRATOR:
        return True

    if user.role != UserRole.TEACHER or not user.teacher_profile:
        raise NotFoundError("Resource not found or out of scope")

    query = db.query(ClassSubjectTeacher).filter(
        ClassSubjectTeacher.teacher_id == user.teacher_profile.id,
        ClassSubjectTeacher.class_id == class_id,
        ClassSubjectTeacher.subject_id == subject_id,
        ClassSubjectTeacher.session_id == session_id
    )

    if section_id is not None:
        # Teacher must have class-wide assignment (section_id is None) OR matching section
        query = query.filter(
            (ClassSubjectTeacher.section_id == section_id) | (ClassSubjectTeacher.section_id.is_(None))
        )

    assignment = query.first()
    if not assignment:
        raise NotFoundError("Resource not found or out of scope")
    return True


def check_teacher_class_scope(
    db: Session,
    user: User,
    class_id: int,
    session_id: Optional[int] = None,
    section_id: Optional[int] = None
) -> bool:
    """
    Verifies that a teacher teaches at least one subject in the given class (C-02, M-01).
    Returns 404 if out of scope.
    """
    if user.role == UserRole.ADMINISTRATOR:
        return True

    if user.role != UserRole.TEACHER or not user.teacher_profile:
        raise NotFoundError("Resource not found or out of scope")

    query = db.query(ClassSubjectTeacher).filter(
        ClassSubjectTeacher.teacher_id == user.teacher_profile.id,
        ClassSubjectTeacher.class_id == class_id
    )
    # No session given -> the active session (an assignment from a past session no longer grants access).
    effective_session = session_id or get_active_session_id(db)
    if effective_session:
        query = query.filter(ClassSubjectTeacher.session_id == effective_session)
    if section_id is not None:
        query = query.filter(
            (ClassSubjectTeacher.section_id == section_id) | (ClassSubjectTeacher.section_id.is_(None))
        )

    has_assignment = query.first()
    if not has_assignment:
        raise NotFoundError("Resource not found or out of scope")
    return True


def get_student_class_section(
    db: Session,
    student_id: int,
    session_id: Optional[int] = None
):
    """Returns (class_id, section_id) effective for the student in the session."""
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        return None, None
    class_id = student.class_id
    section_id = student.section_id
    if session_id:
        enrollment = db.query(Enrollment).filter(
            Enrollment.student_id == student_id,
            Enrollment.session_id == session_id
        ).first()
        if enrollment:
            class_id = enrollment.class_id
            section_id = enrollment.section_id if enrollment.section_id is not None else student.section_id
    return class_id, section_id


def get_teacher_subject_ids(
    db: Session,
    user: User,
    class_id: Optional[int] = None,
    session_id: Optional[int] = None,
    section_id: Optional[int] = None
) -> Optional[set]:
    """
    Subject-level scope helper. Returns None for administrators (unrestricted),
    otherwise the set of subject ids the teacher is assigned to
    (optionally narrowed by class / session / section).
    """
    if user.role == UserRole.ADMINISTRATOR:
        return None
    if user.role != UserRole.TEACHER or not user.teacher_profile:
        return set()
    query = db.query(ClassSubjectTeacher).filter(
        ClassSubjectTeacher.teacher_id == user.teacher_profile.id
    )
    if class_id is not None:
        query = query.filter(ClassSubjectTeacher.class_id == class_id)
    if session_id is not None:
        query = query.filter(ClassSubjectTeacher.session_id == session_id)
    if section_id is not None:
        query = query.filter(
            (ClassSubjectTeacher.section_id == section_id) | (ClassSubjectTeacher.section_id.is_(None))
        )
    return {a.subject_id for a in query.all()}


def check_teacher_students_section_scope(
    db: Session,
    user: User,
    student_ids: List[int],
    class_id: int,
    subject_id: Optional[int],
    session_id: int
) -> bool:
    """
    Section-level object authorization for bulk writes (marks / attendance).
    Every student written must sit in a section the teacher is assigned to
    (class-wide assignments cover all sections). Out-of-scope -> 404.
    """
    if user.role == UserRole.ADMINISTRATOR:
        return True
    if user.role != UserRole.TEACHER or not user.teacher_profile:
        raise NotFoundError("Resource not found or out of scope")

    query = db.query(ClassSubjectTeacher).filter(
        ClassSubjectTeacher.teacher_id == user.teacher_profile.id,
        ClassSubjectTeacher.class_id == class_id,
        ClassSubjectTeacher.session_id == session_id
    )
    if subject_id is not None:
        query = query.filter(ClassSubjectTeacher.subject_id == subject_id)
    assignments = query.all()
    if not assignments:
        raise NotFoundError("Resource not found or out of scope")
    if any(a.section_id is None for a in assignments):
        return True
    allowed_sections = {a.section_id for a in assignments}
    for sid in student_ids:
        _, sec = get_student_class_section(db, sid, session_id)
        if sec is None or sec not in allowed_sections:
            raise NotFoundError("Resource not found or out of scope")
    return True


def teacher_allowed_sections(
    db: Session,
    user: User,
    class_id: int,
    subject_id: Optional[int],
    session_id: int
) -> Optional[set]:
    """None => all sections allowed (admin or class-wide assignment); else the allowed section ids."""
    if user.role == UserRole.ADMINISTRATOR:
        return None
    if user.role != UserRole.TEACHER or not user.teacher_profile:
        return set()
    query = db.query(ClassSubjectTeacher).filter(
        ClassSubjectTeacher.teacher_id == user.teacher_profile.id,
        ClassSubjectTeacher.class_id == class_id,
        ClassSubjectTeacher.session_id == session_id
    )
    if subject_id is not None:
        query = query.filter(ClassSubjectTeacher.subject_id == subject_id)
    assignments = query.all()
    if any(a.section_id is None for a in assignments):
        return None
    return {a.section_id for a in assignments}


def check_student_scope(
    db: Session,
    user: User,
    student_id: int,
    session_id: Optional[int] = None
) -> bool:
    """
    Object-level scoping for student records (C-02, R-007, T-004).
    - Students can ONLY view their own records.
    - Teachers can ONLY view students who belong to classes/sections they teach.
    - Administrators have institutional access.
    Returns 404 on out-of-scope access.
    """
    if user.role == UserRole.ADMINISTRATOR:
        return True

    if user.role == UserRole.STUDENT:
        if not user.student_profile or user.student_profile.id != student_id:
            raise NotFoundError("Resource not found or out of scope")
        return True

    if user.role == UserRole.TEACHER:
        if not user.teacher_profile:
            raise NotFoundError("Resource not found or out of scope")

        student = db.query(Student).filter(Student.id == student_id).first()
        if not student:
            raise NotFoundError("Resource not found or out of scope")

        # The teacher must teach the student's class AND section in that session (any subject).
        # A student without a section is only covered by a class-wide assignment.
        effective_session = session_id or get_active_session_id(db)
        class_id, section_id = get_student_class_section(db, student_id, effective_session)
        scope = load_teacher_scope(db, user, session_id)
        if not scope.covers_student(class_id, section_id):
            raise NotFoundError("Resource not found or out of scope")
        return True

    raise NotFoundError("Resource not found or out of scope")
