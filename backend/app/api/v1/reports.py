import threading
from contextlib import contextmanager
from typing import Optional
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from backend.app.api.deps import (
    check_student_scope,
    check_teacher_class_scope,
    require_classroom_account,
    get_db,
    limit_per_user,
    require_teacher_or_admin,
    teacher_class_limits,
    teacher_student_subject_ids,
)
from backend.app.core.exceptions import ServiceUnavailableError
from backend.app.core.rate_limit import EXPORTS_PER_USER
from backend.app.models.user import User, UserRole
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.report_service import (
    generate_class_report_excel,
    generate_student_report_excel,
    generate_student_report_pdf,
)

router = APIRouter(prefix="/reports", tags=["Reports & Exports"])

# At most two exports are generated at the same time (memory). The handlers below are plain `def`
# functions, so FastAPI runs them in its thread pool: the blocking database and file work never stalls
# the event loop, and a request that cannot get a slot within 20 seconds gets a clear 503 instead of hanging.
_export_slots = threading.BoundedSemaphore(2)


@contextmanager
def export_slot():
    if not _export_slots.acquire(timeout=20):
        raise ServiceUnavailableError("Another report is being prepared. Please try again in a moment.")
    try:
        yield
    finally:
        _export_slots.release()


def _student_subjects_for(db: Session, user: User, student_id: int, session_id: int):
    """Teachers' student reports contain only the subjects they teach to that student; None = everything."""
    if user.role == UserRole.TEACHER:
        return teacher_student_subject_ids(db, user, student_id, session_id)
    return None


@router.get("/student/{student_id}/pdf", dependencies=[Depends(limit_per_user(EXPORTS_PER_USER))])
def api_student_report_pdf(
    student_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_classroom_account)
):
    """
    R-013, UI-007, C-02, M-06: Export student progress report in PDF format.
    """
    check_student_scope(db=db, user=current_user, student_id=student_id, session_id=session_id)
    allowed_subjects = _student_subjects_for(db, current_user, student_id, session_id)
    with export_slot():
        pdf_buffer = generate_student_report_pdf(
            db=db,
            student_id=student_id,
            session_id=session_id,
            requester_role=current_user.role.value,
            allowed_subject_ids=allowed_subjects,
        )
    create_audit_entry(
        db=db,
        user_id=current_user.id,
        action="report.exported_pdf",
        entity_name="student_report",
        entity_id=student_id,
        new_values={"session_id": session_id, "format": "pdf"},
        reason="User downloaded student PDF report"
    )
    db.commit()

    return StreamingResponse(
        pdf_buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=student_{student_id}_report.pdf"}
    )


@router.get("/student/{student_id}/excel", dependencies=[Depends(limit_per_user(EXPORTS_PER_USER))])
def api_student_report_excel(
    student_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_classroom_account)
):
    """
    R-013, UI-007, C-02, M-06: Export student progress report in Excel format.
    """
    check_student_scope(db=db, user=current_user, student_id=student_id, session_id=session_id)
    allowed_subjects = _student_subjects_for(db, current_user, student_id, session_id)
    with export_slot():
        excel_buffer = generate_student_report_excel(
            db=db,
            student_id=student_id,
            session_id=session_id,
            requester_role=current_user.role.value,
            allowed_subject_ids=allowed_subjects,
        )
    create_audit_entry(
        db=db,
        user_id=current_user.id,
        action="report.exported_excel",
        entity_name="student_report",
        entity_id=student_id,
        new_values={"session_id": session_id, "format": "excel"},
        reason="User downloaded student Excel report"
    )
    db.commit()

    return StreamingResponse(
        excel_buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=student_{student_id}_report.xlsx"}
    )


@router.get("/class/{class_id}/excel", dependencies=[Depends(limit_per_user(EXPORTS_PER_USER))])
def api_class_report_excel(
    class_id: int,
    session_id: int,
    section_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    R-013, UI-007, C-02, M-06: Export class performance summary in Excel format.
    Teachers get only the students in the sections they teach, and figures for their own subjects.
    """
    check_teacher_class_scope(
        db=db,
        user=current_user,
        class_id=class_id,
        session_id=session_id,
        section_id=section_id
    )
    allowed_subjects = allowed_students = None
    if current_user.role == UserRole.TEACHER:
        allowed_subjects, allowed_students = teacher_class_limits(db, current_user, class_id, session_id)
    with export_slot():
        excel_buffer = generate_class_report_excel(
            db=db,
            class_id=class_id,
            session_id=session_id,
            section_id=section_id,
            requester_role=current_user.role.value,
            allowed_subject_ids=allowed_subjects,
            allowed_student_ids=allowed_students,
        )
    create_audit_entry(
        db=db,
        user_id=current_user.id,
        action="class_report.exported_excel",
        entity_name="class_report",
        entity_id=class_id,
        new_values={"session_id": session_id, "section_id": section_id, "format": "excel"},
        reason="Teacher or Admin exported class summary report"
    )
    db.commit()

    return StreamingResponse(
        excel_buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=class_{class_id}_summary.xlsx"}
    )
