from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.exceptions import ConflictError, NotFoundError
from backend.app.models.institution import AcademicSession, Class, Section
from backend.app.models.student_support import CoordinatorAssignment
from backend.app.models.user import User, UserRole
from backend.app.services.academic_context import academic_context
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.institution_service import get_class_subjects


class AssignmentInput(BaseModel):
    class_id: int = Field(gt=0)
    section_id: int | None = Field(default=None, gt=0)


def coordinator_sections(db: Session, coordinator_id: int, class_id: int) -> set[int] | None:
    rows = db.query(CoordinatorAssignment.section_id).filter_by(coordinator_id=coordinator_id, class_id=class_id).all()
    sections = {row[0] for row in rows}
    return None if None in sections else sections


def coordination_options(db: Session, coordinator: User, session_id: int):
    grants = db.query(CoordinatorAssignment, Class).join(Class, Class.id == CoordinatorAssignment.class_id).filter(
        CoordinatorAssignment.coordinator_id == coordinator.id, Class.session_id == session_id,
    ).order_by(Class.name, Class.id).all()
    classes = {}
    allowed_sections = {}
    for grant, school_class in grants:
        classes[school_class.id] = school_class.name
        allowed_sections.setdefault(school_class.id, set()).add(grant.section_id)
    sections = {class_id: [] for class_id in classes}
    for section in db.query(Section).filter(Section.class_id.in_(classes)).order_by(Section.name):
        allowed = allowed_sections[section.class_id]
        if None in allowed or section.id in allowed:
            sections[section.class_id].append({"id": section.id, "name": section.name})
    return [
        {"id": class_id, "name": name, "sections": sections[class_id],
         "subjects": [{"id": subject.id, "name": subject.name} for subject in get_class_subjects(db, class_id)]}
        for class_id, name in classes.items()
    ]


def get_coordinator(db: Session, user_id: int, *, lock=False):
    query = db.query(User).filter_by(id=user_id, role=UserRole.COORDINATOR)
    if lock:
        query = query.with_for_update().populate_existing()
    user = query.first()
    if not user:
        raise NotFoundError("Coordinator account not found")
    return user


def access_details(db: Session, user_id: int):
    user = get_coordinator(db, user_id)
    rows = db.query(CoordinatorAssignment, Class.name, Section.name, AcademicSession.name).join(
        Class, Class.id == CoordinatorAssignment.class_id
    ).outerjoin(Section, Section.id == CoordinatorAssignment.section_id).join(
        AcademicSession, AcademicSession.id == Class.session_id
    ).filter(CoordinatorAssignment.coordinator_id == user.id).order_by(AcademicSession.name, Class.name, Section.name)
    return {"user_id": user.id, "username": user.username, "assignments": [
        {"id": assignment.id, "class_id": assignment.class_id, "section_id": assignment.section_id,
         "session_name": session, "class_name": class_name, "section_name": section_name}
        for assignment, class_name, section_name, session in rows
    ]}


def grant_access(db: Session, admin: User, user_id: int, payload: AssignmentInput):
    coordinator = get_coordinator(db, user_id, lock=True)
    school_class = db.get(Class, payload.class_id)
    if not school_class:
        raise NotFoundError("Class not found")
    academic_context(db, school_class.session_id, payload.class_id, payload.section_id)
    grant = db.query(CoordinatorAssignment).filter_by(coordinator_id=user_id, **payload.model_dump()).first()
    if grant:
        return access_details(db, coordinator.id)
    db.add(CoordinatorAssignment(coordinator_id=user_id, **payload.model_dump()))
    create_audit_entry(db, admin.id, "coordinator.access_granted", "user", user_id, new_values=payload.model_dump())
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Coordinator assignments changed. Refresh and try again") from exc
    return access_details(db, coordinator.id)


def revoke_access(db: Session, admin: User, user_id: int, assignment_id: int):
    coordinator = get_coordinator(db, user_id, lock=True)
    grant = db.query(CoordinatorAssignment).filter_by(id=assignment_id, coordinator_id=user_id).first()
    if not grant:
        raise NotFoundError("Coordinator assignment not found")
    create_audit_entry(db, admin.id, "coordinator.access_revoked", "user", user_id,
                       old_values={"class_id": grant.class_id, "section_id": grant.section_id})
    db.delete(grant)
    db.commit()
    return access_details(db, coordinator.id)
