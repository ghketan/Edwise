from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from backend.app.core.exceptions import NotFoundError
from backend.app.models.institution import AcademicSession, Class, Enrollment, Section, Student
from backend.app.services.institution_service import get_class_subjects


def academic_context(db: Session, session_id: int, class_id: int, section_id=None, subject_id=None):
    session = db.get(AcademicSession, session_id)
    school_class = db.get(Class, class_id)
    if not session or not school_class or school_class.session_id != session.id:
        raise NotFoundError("Class not found in this academic session")
    if section_id is not None:
        section = db.get(Section, section_id)
        if not section or section.class_id != class_id:
            raise NotFoundError("Section not found in this class")
    if subject_id is not None and subject_id not in {subject.id for subject in get_class_subjects(db, class_id)}:
        raise NotFoundError("Subject not found in this class")
    return session


def class_roster(db: Session, session_id: int, class_id: int, section_id=None):
    """Student and effective section, with the same legacy fallback as academic writes."""
    effective_section = func.coalesce(Enrollment.section_id, Student.section_id)
    roster = db.query(Student, effective_section.label("section_id")).outerjoin(
        Enrollment, and_(Enrollment.student_id == Student.id, Enrollment.session_id == session_id)
    ).filter(or_(
        and_(Enrollment.id.is_(None), Student.class_id == class_id),
        and_(Enrollment.class_id == class_id, Enrollment.status == "active"),
    ))
    if section_id is not None:
        roster = roster.filter(effective_section == section_id)
    return roster
