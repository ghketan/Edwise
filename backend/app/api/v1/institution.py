from typing import List, Optional
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from backend.app.api.deps import (
    check_teacher_class_scope,
    filter_students_for_teacher,
    get_current_user,
    require_classroom_account,
    get_db,
    load_teacher_scope,
    require_admin,
    require_teacher_or_admin,
)
from backend.app.core.exceptions import ForbiddenError, NotFoundError
from backend.app.models.institution import ClassSubjectTeacher, Enrollment, Student
from backend.app.models.user import User, UserRole
from backend.app.schemas.institution import (
    AcademicSessionCreate,
    AcademicSessionResponse,
    ClassCreate,
    ClassResponse,
    ClassSubjectAssign,
    EnrollmentCreate,
    EnrollmentResponse,
    SectionCreate,
    SectionResponse,
    ReissueClaimCodesRequest,
    RosterImportResponse,
    StudentResponse,
    StudentRosterImport,
    SubjectCreate,
    SubjectResponse,
    TeacherAssignmentCreate,
    TeacherAssignmentResponse,
    TeacherCreate,
    TeacherCreateResponse,
    TeacherResponse,
)
from backend.app.services.institution_service import (
    assign_subject_to_class,
    assign_teacher_to_subject,
    create_class,
    create_section,
    create_session,
    create_subject,
    create_teacher,
    enroll_student,
    get_active_session,
    get_class_subjects,
    get_classes,
    get_sections,
    get_sessions,
    get_students,
    get_subjects,
    get_teacher_assignments,
    get_teachers,
    import_student_roster,
    reissue_claim_codes,
    remove_subject_from_class,
)

router = APIRouter(prefix="/institution", tags=["Institution Management"])


# Academic Sessions
@router.post("/sessions", response_model=AcademicSessionResponse)
def api_create_session(
    session_in: AcademicSessionCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    return create_session(db, session_in, user_id=admin.id)


@router.get("/sessions", response_model=List[AcademicSessionResponse])
def api_get_sessions(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return get_sessions(db)


@router.get("/sessions/active", response_model=Optional[AcademicSessionResponse])
def api_get_active_session(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return get_active_session(db)


# Classes & Sections
@router.post("/classes", response_model=ClassResponse)
def api_create_class(
    class_in: ClassCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    return create_class(db, class_in, user_id=admin.id)


@router.get("/classes", response_model=List[ClassResponse])
def api_get_classes(
    session_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    return get_classes(db, session_id=session_id)


@router.post("/sections", response_model=SectionResponse)
def api_create_section(
    section_in: SectionCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    return create_section(db, section_in, user_id=admin.id)


@router.get("/classes/{class_id}/sections", response_model=List[SectionResponse])
def api_get_sections(class_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_classroom_account)):
    return get_sections(db, class_id=class_id)


# Class-Specific Subjects (Independent per Class/Grade)
@router.get("/classes/{class_id}/subjects", response_model=List[SubjectResponse])
def api_get_class_subjects(class_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_classroom_account)):
    """Retrieve subjects configured independently for a specific class."""
    return get_class_subjects(db, class_id=class_id)


@router.post("/classes/{class_id}/subjects", response_model=SubjectResponse)
def api_assign_class_subject(
    class_id: int,
    payload: ClassSubjectAssign,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    """Assign an existing subject or create and link a new subject to a specific class."""
    subject_data = None
    if payload.name and payload.code:
        subject_data = {
            "name": payload.name,
            "code": payload.code,
            "description": payload.description
        }
    return assign_subject_to_class(
        db,
        class_id=class_id,
        subject_id=payload.subject_id,
        subject_data=subject_data,
        user_id=admin.id
    )


@router.delete("/classes/{class_id}/subjects/{subject_id}")
def api_remove_class_subject(
    class_id: int,
    subject_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    """Remove a subject association from a specific class."""
    return remove_subject_from_class(db, class_id=class_id, subject_id=subject_id, user_id=admin.id)


# Subjects
@router.post("/subjects", response_model=SubjectResponse)
def api_create_subject(
    subject_in: SubjectCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    return create_subject(db, subject_in, user_id=admin.id)


@router.get("/subjects", response_model=List[SubjectResponse])
def api_get_subjects(db: Session = Depends(get_db), current_user: User = Depends(require_classroom_account)):
    return get_subjects(db)


# Teachers
@router.post("/teachers", response_model=TeacherCreateResponse)
def api_create_teacher(
    teacher_in: TeacherCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    """
    Creates a teacher. With create_user_account=true and no initial_password, a random one-time
    password is generated and returned ONCE in `initial_password`; the teacher must change it at first sign-in.
    """
    teacher, generated_password = create_teacher(db, teacher_in, admin_user_id=admin.id)
    result = TeacherCreateResponse.model_validate(teacher)
    result.initial_password = generated_password
    return result


@router.get("/teachers", response_model=List[TeacherResponse])
def api_get_teachers(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return get_teachers(db)


# Students & Roster
@router.post("/roster/import", response_model=RosterImportResponse)
def api_import_roster(
    roster_in: StudentRosterImport,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    """Imports students and returns a one-time claim code for each NEW student (shown only now)."""
    return import_student_roster(db, roster_in.students, admin_user_id=admin.id)


@router.post("/roster/claim-codes")
def api_reissue_claim_codes(
    payload: ReissueClaimCodesRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    """Re-issue claim codes for students who have not claimed their account yet (whole class or a list)."""
    return {"claim_codes": reissue_claim_codes(
        db,
        class_id=payload.class_id,
        admission_numbers=payload.admission_numbers,
        admin_user_id=admin.id,
    )}


def _teacher_view(student: Student) -> StudentResponse:
    """Teachers see who their students are, not how to contact them or how their login is linked."""
    return StudentResponse.model_validate(student).model_copy(
        update={"contact_email": None, "contact_phone": None, "user_id": None}
    )


@router.get("/students", response_model=List[StudentResponse])
def api_get_students(
    class_id: Optional[int] = None,
    section_id: Optional[int] = None,
    session_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    C-02: Teachers only see students in the classes AND sections they teach (for the given session,
    default: the active one), without contact details. Administrators see everything.
    """
    if current_user.role == UserRole.TEACHER:
        if class_id:
            check_teacher_class_scope(
                db=db, user=current_user, class_id=class_id, session_id=session_id, section_id=section_id
            )
            students = get_students(db, class_id=class_id, section_id=section_id)
        else:
            class_ids = load_teacher_scope(db, current_user, session_id).class_ids() or set()
            if not class_ids:
                return []
            query = db.query(Student).filter(Student.class_id.in_(class_ids))
            if section_id:
                query = query.filter(Student.section_id == section_id)
            students = query.all()
        visible = filter_students_for_teacher(db, current_user, students, session_id)
        return [_teacher_view(st) for st in visible]

    return get_students(db, class_id=class_id, section_id=section_id)


# Enrollments
@router.post("/enrollments", response_model=EnrollmentResponse)
def api_enroll_student(
    enroll_in: EnrollmentCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    return enroll_student(db, enroll_in, user_id=admin.id)


# Teacher Assignments
@router.post("/assignments/teachers", response_model=TeacherAssignmentResponse)
def api_assign_teacher(
    assignment_in: TeacherAssignmentCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    return assign_teacher_to_subject(db, assignment_in, user_id=admin.id)


@router.get("/assignments/teachers", response_model=List[TeacherAssignmentResponse])
def api_get_all_teacher_assignments(
    session_id: Optional[int] = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    query = db.query(ClassSubjectTeacher)
    if session_id:
        query = query.filter(ClassSubjectTeacher.session_id == session_id)
    return query.all()


@router.get("/teachers/{teacher_id}/assignments", response_model=List[TeacherAssignmentResponse])
def api_get_teacher_assignments(
    teacher_id: int,
    session_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher_or_admin)
):
    """
    C-02: Teachers can only view their own assignment scopes.
    """
    if current_user.role == UserRole.TEACHER:
        if not current_user.teacher_profile or current_user.teacher_profile.id != teacher_id:
            raise ForbiddenError("Teachers can only inspect their own assignment scopes")

    return get_teacher_assignments(db, teacher_id=teacher_id, session_id=session_id)
