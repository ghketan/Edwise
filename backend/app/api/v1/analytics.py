from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from backend.app.api.deps import (
    check_student_scope,
    check_teacher_class_scope,
    check_teacher_scope,
    require_classroom_account,
    get_db,
    require_teacher_or_admin,
    teacher_class_limits,
    teacher_student_subject_ids,
)
from backend.app.core.exceptions import NotFoundError, ValidationError
from backend.app.models.academics import Exam
from backend.app.models.user import User, UserRole
from backend.app.schemas.academics import AILessonPlanResponse
from backend.app.schemas.analytics import (
    AttendanceAnalyticsResponse,
    DecliningPerformanceResponse,
    ExamAnalyticsResponse,
    StudentBadgesResponse,
    StudentVsClassAnalytics,
)
from backend.app.services.academics_service import generate_ai_lesson_plan
from backend.app.services.analytics_service import (
    get_attendance_analytics,
    get_declining_students,
    get_exam_analytics,
    get_student_badges,
    get_student_vs_class_analytics,
)

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("/attendance", response_model=AttendanceAnalyticsResponse)
def api_attendance_analytics(
    session_id: int,
    class_id: Optional[int] = None,
    student_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_classroom_account)
):
    """
    R-008, C-01, C-02: Scoped attendance analytics.
    Students: own data only. Teachers: a student or class they teach, limited to their own subjects
    and sections (a class_id or student_id is required). Administrators: institution-wide.
    """
    subject_ids = None
    student_ids = None

    if current_user.role == UserRole.STUDENT:
        if not current_user.student_profile:
            raise NotFoundError("Resource not found or out of scope")
        student_id = current_user.student_profile.id
        class_id = None
    elif current_user.role == UserRole.TEACHER:
        if student_id:
            check_student_scope(db=db, user=current_user, student_id=student_id, session_id=session_id)
            subject_ids = teacher_student_subject_ids(db, current_user, student_id, session_id)
        elif class_id:
            check_teacher_class_scope(db=db, user=current_user, class_id=class_id, session_id=session_id)
            subject_ids, student_ids = teacher_class_limits(db, current_user, class_id, session_id)
        else:
            raise ValidationError("class_id or student_id is required")
    elif student_id:
        check_student_scope(db=db, user=current_user, student_id=student_id, session_id=session_id)

    return get_attendance_analytics(
        db=db,
        session_id=session_id,
        class_id=class_id,
        student_id=student_id,
        subject_ids=subject_ids,
        student_ids=student_ids,
    )


@router.get("/exams/{exam_id}", response_model=ExamAnalyticsResponse)
def api_exam_analytics(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    C-02: Teachers can only view exam analytics for exams they teach.
    """
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if not exam:
        raise NotFoundError("Exam not found")

    check_teacher_scope(
        db=db,
        user=current_user,
        class_id=exam.class_id,
        subject_id=exam.subject_id,
        session_id=exam.session_id,
        section_id=exam.section_id
    )

    allowed_students = None
    if current_user.role == UserRole.TEACHER:
        # Only the students in the sections this teacher teaches count towards the statistics.
        _, allowed_students = teacher_class_limits(db, current_user, exam.class_id, exam.session_id)
    return get_exam_analytics(db=db, exam_id=exam_id, allowed_student_ids=allowed_students)


@router.get("/student-vs-class/{student_id}", response_model=StudentVsClassAnalytics)
def api_student_vs_class_analytics(
    student_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_classroom_account)
):
    """
    R-007, R-008, C-02: Student vs Class comparative analytics.
    Students see only their own record; teachers see the student's results in the subjects they teach.
    """
    check_student_scope(db=db, user=current_user, student_id=student_id, session_id=session_id)
    allowed_subjects = None
    if current_user.role == UserRole.TEACHER:
        allowed_subjects = teacher_student_subject_ids(db, current_user, student_id, session_id)
    return get_student_vs_class_analytics(
        db=db,
        student_id=student_id,
        session_id=session_id,
        allowed_subject_ids=allowed_subjects,
    )


@router.get("/declining-performance/{class_id}", response_model=DecliningPerformanceResponse)
def api_declining_performance(
    class_id: int,
    session_id: int,
    min_consecutive_drops: int = Query(2, ge=1, le=10),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    R-008, C-02, M-08: Detects students whose exam performance has dropped across consecutive assessments.
    Teachers only see their own subjects and the students in their sections.
    """
    check_teacher_class_scope(db=db, user=current_user, class_id=class_id, session_id=session_id)
    subjects = students = None
    if current_user.role == UserRole.TEACHER:
        subjects, students = teacher_class_limits(db, current_user, class_id, session_id)
    return get_declining_students(
        db=db,
        session_id=session_id,
        class_id=class_id,
        min_consecutive_drops=min_consecutive_drops,
        allowed_subject_ids=subjects,
        allowed_student_ids=students,
    )


@router.get("/ai-lesson-plan/{class_id}", response_model=AILessonPlanResponse)
def api_ai_lesson_plan(
    class_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    Remedial lesson plan generator (rule-based): analyses recorded marks, picks the lowest performing
    subject and builds a weekly schedule. Teachers get a plan from their own subjects and sections only.
    """
    check_teacher_class_scope(db=db, user=current_user, class_id=class_id, session_id=session_id)
    subjects = students = None
    if current_user.role == UserRole.TEACHER:
        subjects, students = teacher_class_limits(db, current_user, class_id, session_id)
    return generate_ai_lesson_plan(
        db=db,
        class_id=class_id,
        session_id=session_id,
        allowed_subject_ids=subjects,
        allowed_student_ids=students,
    )


@router.get("/student-badges/{student_id}", response_model=StudentBadgesResponse)
def api_student_badges(
    student_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_classroom_account)
):
    """
    Student achievement badges, computed from the student's own results only (no rank, no peer comparison).
    """
    check_student_scope(db=db, user=current_user, student_id=student_id, session_id=session_id)
    return get_student_badges(db=db, student_id=student_id, session_id=session_id)
