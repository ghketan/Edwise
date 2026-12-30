from typing import List, Optional
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from backend.app.api.deps import (
    get_client_ip,
    require_classroom_account,
    get_db,
    get_student_class_section,
    limit_per_user,
    load_teacher_scope,
    require_student,
    require_teacher_or_admin,
)
from backend.app.core.exceptions import ConflictError, NotFoundError, ValidationError
from backend.app.core.rate_limit import DOUBTS_PER_USER
from backend.app.models.academics import DoubtQuestion
from backend.app.models.institution import Subject
from backend.app.models.user import User, UserRole
from backend.app.schemas.academics import DoubtAnswer, DoubtCreate, DoubtResponse
from backend.app.services.academics_service import answer_doubt, create_doubt, get_doubts
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.institution_service import get_class_subjects

router = APIRouter(prefix="/doubts", tags=["Doubts & Guidance"])


@router.post("", response_model=DoubtResponse, dependencies=[Depends(limit_per_user(DOUBTS_PER_USER))])
def api_create_doubt(
    payload: DoubtCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_student)
):
    """
    Student submits an academic question/doubt tagged to a subject.
    """
    if not current_user.student_profile:
        raise ValidationError("Student profile required to submit doubts")

    student_class_id, _ = get_student_class_section(db, current_user.student_profile.id, payload.session_id)
    if payload.subject_id not in {sub.id for sub in get_class_subjects(db, student_class_id)}:
        raise ValidationError("This subject is not part of your class")

    doubt = create_doubt(
        db=db,
        student_id=current_user.student_profile.id,
        session_id=payload.session_id,
        subject_id=payload.subject_id,
        question=payload.question
    )

    subj = db.query(Subject).filter(Subject.id == doubt.subject_id).first()
    return DoubtResponse(
        id=doubt.id,
        session_id=doubt.session_id,
        student_id=doubt.student_id,
        subject_id=doubt.subject_id,
        question=doubt.question,
        answer=doubt.answer,
        answered_by=doubt.answered_by,
        answered_by_name=None,
        answered_at=doubt.answered_at,
        is_resolved=doubt.is_resolved,
        created_at=doubt.created_at,
        updated_at=doubt.updated_at,
        student_name=current_user.student_profile.full_name,
        student_roll=current_user.student_profile.admission_number,
        subject_name=subj.name if subj else "Subject"
    )


@router.get("", response_model=List[DoubtResponse])
def api_get_doubts(
    session_id: int,
    subject_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_classroom_account)
):
    """
    Retrieve doubts:
    - Students see only their own doubts and teacher responses.
    - Teachers and Admins see class and subject doubts to review and answer.
    """
    student_id = None
    if current_user.role == UserRole.STUDENT:
        if not current_user.student_profile:
            return []
        student_id = current_user.student_profile.id

    doubts = get_doubts(
        db=db,
        session_id=session_id,
        student_id=student_id,
        subject_id=subject_id
    )

    if current_user.role == UserRole.TEACHER:
        scope = load_teacher_scope(db, current_user, session_id)
        placement = {}  # student_id -> (class_id, section_id)

        def _may_handle(d) -> bool:
            if d.student_id not in placement:
                placement[d.student_id] = get_student_class_section(db, d.student_id, d.session_id)
            class_id, section_id = placement[d.student_id]
            return scope.covers_subject_for_student(class_id, section_id, d.subject_id)

        doubts = [d for d in doubts if _may_handle(d)]

    res = []
    for d in doubts:
        res.append(DoubtResponse(
            id=d.id,
            session_id=d.session_id,
            student_id=d.student_id,
            subject_id=d.subject_id,
            question=d.question,
            answer=d.answer,
            answered_by=d.answered_by,
            answered_by_name=d.teacher.full_name if d.teacher else ("Administration" if d.is_resolved else None),
            answered_at=d.answered_at,
            is_resolved=d.is_resolved,
            created_at=d.created_at,
            updated_at=d.updated_at,
            student_name=d.student.full_name if d.student else "Student",
            student_roll=d.student.admission_number if d.student else "N/A",
            subject_name=d.subject.name if d.subject else "Subject"
        ))
    return res


@router.post("/{doubt_id}/answer", response_model=DoubtResponse)
def api_answer_doubt(
    doubt_id: int,
    payload: DoubtAnswer,
    http_req: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    Teacher or Administrator submits resolution answer to student doubt.
    A teacher may only answer doubts for subjects they teach to that student's class and section,
    and may not overwrite a colleague's answer.
    """
    teacher_id = current_user.teacher_profile.id if current_user.teacher_profile else None
    existing = db.query(DoubtQuestion).filter(DoubtQuestion.id == doubt_id).first()
    if not existing:
        raise NotFoundError("Doubt not found or out of scope")

    if current_user.role == UserRole.TEACHER:
        class_id, section_id = get_student_class_section(db, existing.student_id, existing.session_id)
        scope = load_teacher_scope(db, current_user, existing.session_id)
        if not scope.covers_subject_for_student(class_id, section_id, existing.subject_id):
            raise NotFoundError("Doubt not found or out of scope")
        if existing.answer and existing.answered_by not in (None, teacher_id):
            raise ConflictError("This doubt was already answered by another teacher")

    had_answer = bool(existing.answer)
    doubt = answer_doubt(
        db=db,
        doubt_id=doubt_id,
        teacher_id=teacher_id,
        answer=payload.answer
    )
    create_audit_entry(
        db=db,
        user_id=current_user.id,
        action="doubt.answered",
        entity_name="doubt",
        entity_id=doubt.id,
        old_values={"had_answer": had_answer},
        new_values={"is_resolved": True},
        reason="Teacher answered a student doubt",
        ip_address=get_client_ip(http_req),
    )
    db.commit()
    return DoubtResponse(
        id=doubt.id,
        session_id=doubt.session_id,
        student_id=doubt.student_id,
        subject_id=doubt.subject_id,
        question=doubt.question,
        answer=doubt.answer,
        answered_by=doubt.answered_by,
        answered_by_name=doubt.teacher.full_name if doubt.teacher else ("Administration" if doubt.is_resolved else None),
        answered_at=doubt.answered_at,
        is_resolved=doubt.is_resolved,
        created_at=doubt.created_at,
        updated_at=doubt.updated_at,
        student_name=doubt.student.full_name if doubt.student else "Student",
        student_roll=doubt.student.admission_number if doubt.student else "N/A",
        subject_name=doubt.subject.name if doubt.subject else "Subject"
    )
