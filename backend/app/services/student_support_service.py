from collections import defaultdict
from datetime import timedelta

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from backend.app.api.deps import load_teacher_scope
from backend.app.core.config import school_today
from backend.app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from backend.app.core.scope import TeacherScope
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.audit import AuditLog
from backend.app.models.institution import ClassSubjectTeacher, Student, Teacher
from backend.app.models.student_support import SupportCase
from backend.app.models.user import User, UserRole
from backend.app.schemas.student_support import (
    Assignee, AttendanceEvidence, AttendanceFact, CaseResult, CaseUpdate, FollowUpPlan,
    MarkFact, MarksEvidence, ReviewDecision, ReviewEvidence, ReviewItem, ReviewQuery, ReviewQueue, SupportContext,
)
from backend.app.services.academic_context import academic_context, class_roster
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.coordinator_service import coordinator_sections
from backend.app.services.school_import_service import digest

ACTIVE_STATUSES = {"assigned", "action_taken"}
CASE_CHANGED = "The review or follow-up changed. Reload it before trying again"


def context_for_staff(db: Session, user: User, context: SupportContext):
    if user.role == UserRole.COORDINATOR:
        sections = coordinator_sections(db, user.id, context.class_id)
        scope = TeacherScope.from_rows((context.class_id, context.subject_id, section)
                                       for section in (sections if sections is not None else [None]))
    else:
        scope = load_teacher_scope(db, user, context.session_id)
    subjects = scope.subjects_for_class(context.class_id)
    if subjects is not None and context.subject_id not in subjects:
        raise NotFoundError()
    if context.section_id is not None and not scope.covers_subject_for_student(
        context.class_id, context.section_id, context.subject_id
    ):
        raise NotFoundError()
    session = academic_context(db, context.session_id, context.class_id, context.section_id, context.subject_id)
    return session, scope


def _case_key(context, student_id, section_id):
    return f"{context.session_id}/{context.class_id}/{context.subject_id}/{section_id or 0}/{student_id}"


def scoped_cases(db: Session, context: SupportContext, scope: TeacherScope):
    cases = db.query(SupportCase).filter_by(session_id=context.session_id, class_id=context.class_id,
                                            subject_id=context.subject_id)
    if context.section_id is not None:
        return cases.filter_by(section_id=context.section_id)
    if not scope.unrestricted:
        sections = {section for class_id, subject_id, section in scope.entries
                    if (class_id, subject_id) == (context.class_id, context.subject_id)}
        if None not in sections:
            cases = cases.filter(SupportCase.section_id.in_(sections))
    return cases


def _attendance_evidence(records, expected_dates, query: ReviewQuery):
    excused = sum(row.status == "excused" for row in records)
    recorded = sum(row.status in {"present", "late", "absent"} for row in records)
    covered_dates = {row.date for row in records if row.status in {"present", "late", "absent", "excused"}}
    if recorded < query.min_attendance or expected_dates - covered_dates:
        return None, True
    attended = sum(row.status in {"present", "late"} for row in records)
    rate = 100 * attended / recorded
    if rate >= query.attendance_below:
        return None, False
    return AttendanceEvidence(
        attended=attended, recorded=recorded, excused=excused, expected=len(expected_dates), rate=round(rate, 2),
        threshold=query.attendance_below, minimum=query.min_attendance,
        records=[AttendanceFact(id=row.id, date=row.date, status=row.status, updated_at=row.updated_at) for row in records],
    ), False


def _marks_evidence(exams, student, section, grades, query: ReviewQuery):
    types = defaultdict(list)
    for exam in exams:
        if exam.section_id in (None, section):
            types[exam.exam_type].append(exam)
    has_pair = False
    for exam_type, group in types.items():
        # Each group is most recent first. Never skip a missing latest result in order to flag a decline.
        latest = group[0]
        previous = next((exam for exam in group[1:] if exam.date < latest.date), None)
        if previous is None:
            continue
        marks = [grades.get((exam.id, student.id)) for exam in (previous, latest)]
        if any(mark is None or mark.is_absent or mark.score is None for mark in marks):
            continue
        has_pair = True
        first, last = marks
        drop = 100 * (first.score / previous.max_marks - last.score / latest.max_marks)
        if drop + 1e-9 >= query.marks_drop:
            return MarksEvidence(
                assessment_type=exam_type, drop_points=round(drop, 2), threshold=query.marks_drop,
                records=[MarkFact(exam_id=exam.id, mark_id=mark.id, date=exam.date, name=exam.name,
                                  score=mark.score, max_marks=exam.max_marks, updated_at=mark.updated_at)
                         for exam, mark in zip((previous, latest), marks)],
            ), False
    return None, not has_pair


def read_review_queue(db: Session, user: User, query: ReviewQuery) -> ReviewQueue:
    session, scope = context_for_staff(db, user, query)
    today = school_today()
    end = query.as_of or min(today, session.end_date)
    if not session.start_date <= end <= min(today, session.end_date):
        raise ValidationError("Review end date must be within the academic session and on or before today")
    start = max(session.start_date, end - timedelta(days=query.days - 1))
    result = ReviewQueue(today=today, start_date=start, end_date=end)
    roster = {student.id: (student, section) for student, section in
              class_roster(db, query.session_id, query.class_id, query.section_id).all()
              if scope.covers_subject_for_student(query.class_id, section, query.subject_id)}
    result.students_reviewed = len(roster)
    if not roster:
        return result

    attendance = defaultdict(list)
    expected_dates = defaultdict(set)
    records = db.query(AttendanceRecord).filter(
        AttendanceRecord.session_id == query.session_id, AttendanceRecord.class_id == query.class_id,
        AttendanceRecord.subject_id == query.subject_id, AttendanceRecord.student_id.in_(roster),
        AttendanceRecord.date.between(start, end),
    ).order_by(AttendanceRecord.date, AttendanceRecord.id)
    for row in records:
        section = roster[row.student_id][1]
        if row.section_id in (None, section):
            attendance[row.student_id].append(row)
            expected_dates[section].add(row.date)

    exams = db.query(Exam).filter_by(session_id=query.session_id, class_id=query.class_id,
                                   subject_id=query.subject_id).filter(Exam.date.between(start, end),
                                                                       Exam.max_marks > 0)
    if query.section_id is not None:
        exams = exams.filter(or_(Exam.section_id.is_(None), Exam.section_id == query.section_id))
    exams = exams.order_by(Exam.date.desc(), Exam.id.desc()).all()
    marks = {(mark.exam_id, mark.student_id): mark for mark in db.query(Mark).filter(
        Mark.exam_id.in_([exam.id for exam in exams]), Mark.student_id.in_(roster),
    )}
    cases = {case.context_key: case for case in scoped_cases(db, query, scope).all()}
    for student, section in roster.values():
        attendance_flag, attendance_limited = _attendance_evidence(attendance[student.id], expected_dates[section], query)
        marks_flag, marks_limited = _marks_evidence(exams, student, section, marks, query)
        result.limited_attendance += int(attendance_limited)
        result.limited_marks += int(marks_limited)
        if attendance_flag is None and marks_flag is None:
            continue
        evidence = ReviewEvidence(start_date=start, end_date=end, attendance=attendance_flag, marks=marks_flag)
        # Window/date or threshold adjustments alone do not reopen an already reviewed signal.
        signal_key = digest([
            [(row.id, row.status) for row in attendance_flag.records] if attendance_flag else [],
            [(row.mark_id, row.score, row.max_marks) for row in marks_flag.records] if marks_flag else [],
        ])
        case = cases.get(_case_key(query, student.id, section))
        actionable = case is None or (case.status not in ACTIVE_STATUSES and case.signal_key != signal_key)
        result.items.append(ReviewItem(
            student_id=student.id, student_name=student.full_name, admission_number=student.admission_number,
            section_id=section, signal_key=signal_key, evidence=evidence, case_status=case.status if case else None,
            case_version=case.version if case else 0, actionable=actionable,
            attendance_limited=attendance_limited, marks_limited=marks_limited,
        ))
    result.items.sort(key=lambda row: (not row.actionable, row.student_name.casefold(), row.student_id))
    return result


def eligible_teachers(db: Session, context: SupportContext):
    assignments = db.query(Teacher.id, Teacher.full_name, ClassSubjectTeacher.section_id).join(
        ClassSubjectTeacher, ClassSubjectTeacher.teacher_id == Teacher.id
    ).join(User, User.id == Teacher.user_id).filter(
        ClassSubjectTeacher.session_id == context.session_id, ClassSubjectTeacher.class_id == context.class_id,
        ClassSubjectTeacher.subject_id == context.subject_id, User.role == UserRole.TEACHER,
        User.is_active.is_(True), User.is_verified.is_(True),
    )
    if context.section_id is not None:
        assignments = assignments.filter(or_(ClassSubjectTeacher.section_id.is_(None),
                                              ClassSubjectTeacher.section_id == context.section_id))
    return [Assignee(id=teacher_id, full_name=name, section_id=section)
            for teacher_id, name, section in assignments.distinct().order_by(Teacher.full_name)]


def list_assignees(db: Session, user: User, context: SupportContext):
    _, scope = context_for_staff(db, user, context)
    return [teacher for teacher in eligible_teachers(db, context)
            if teacher.section_id is None or scope.covers_subject_for_student(
                context.class_id, teacher.section_id, context.subject_id
            )]


def _assignee_id(db: Session, user: User, context: SupportContext, section_id, teacher_id):
    if user.role == UserRole.TEACHER:
        own_id = user.teacher_profile.id if user.teacher_profile else None
        if teacher_id not in (None, own_id):
            raise ForbiddenError("Teachers can only assign a follow-up to themselves")
        teacher_id = own_id
    eligible = eligible_teachers(db, context.model_copy(update={"section_id": section_id}))
    if teacher_id is None or not any(teacher.id == teacher_id and teacher.section_id in (None, section_id)
                                      for teacher in eligible):
        raise ValidationError("Choose an active teacher assigned to this student, section and subject")
    return teacher_id


def _set_plan(case: SupportCase, plan: FollowUpPlan, teacher_id: int):
    if plan.due_date < school_today():
        raise ValidationError("Use a due date on or after today")
    case.status = "assigned"
    case.teacher_id = teacher_id
    case.action = plan.action
    case.due_date = plan.due_date
    case.recheck_date = plan.recheck_date
    case.outcome = None


def _snapshot(case: SupportCase):
    return {
        "status": case.status, "teacher_id": case.teacher_id, "action": case.action,
        "due_date": case.due_date.isoformat() if case.due_date else None,
        "recheck_date": case.recheck_date.isoformat() if case.recheck_date else None,
        "outcome": case.outcome, "evidence": case.evidence,
    }


def _write_case(db: Session, user: User, case: SupportCase, event: str, old, details: dict):
    try:
        db.flush()
        note = details.get("note", "")
        create_audit_entry(db, user.id, f"support.{event}", "support_case", case.id,
                           old_values=old, new_values={**_snapshot(case), **details}, reason=note[:255] or None)
        db.commit()
    except (StaleDataError, IntegrityError) as exc:
        db.rollback()
        if isinstance(exc, IntegrityError):
            code = getattr(exc.orig, "pgcode", None)
            if code != "23505" and "UNIQUE constraint failed" not in str(exc.orig):
                raise
        raise ConflictError(CASE_CHANGED) from exc


def _case_result(case: SupportCase, student: Student, teacher_name: str | None):
    deadline = case.due_date if case.status == "assigned" else case.recheck_date
    return CaseResult(
        id=case.id, version=case.version, student_id=case.student_id, student_name=student.full_name,
        admission_number=student.admission_number, section_id=case.section_id, teacher_id=case.teacher_id,
        teacher_name=teacher_name, status=case.status, action=case.action, due_date=case.due_date,
        recheck_date=case.recheck_date, outcome=case.outcome, evidence=case.evidence,
        overdue=bool(case.status in ACTIVE_STATUSES and deadline and deadline < school_today()),
    )


def decide(db: Session, user: User, payload: ReviewDecision):
    context = payload.query
    queue = read_review_queue(db, user, context)
    item = next((row for row in queue.items if row.student_id == payload.student_id), None)
    if not item:
        raise NotFoundError("Review item not found or no longer active")
    if item.signal_key != payload.signal_key or not item.actionable:
        raise ConflictError(CASE_CHANGED)
    key = _case_key(context, item.student_id, item.section_id)
    case = db.query(SupportCase).filter_by(context_key=key).with_for_update().populate_existing().first()
    if (case.version if case else 0) != payload.expected_version:
        raise ConflictError(CASE_CHANGED)
    if case and case.status in ACTIVE_STATUSES:
        raise ConflictError(CASE_CHANGED)
    old = _snapshot(case) if case else None
    if not case:
        case = SupportCase(context_key=key, session_id=context.session_id, class_id=context.class_id,
                           subject_id=context.subject_id, section_id=item.section_id, student_id=item.student_id)
    if payload.decision == "assign":
        teacher_id = _assignee_id(db, user, context, item.section_id, payload.plan.teacher_id)
        _set_plan(case, payload.plan, teacher_id)
    else:
        case.status = "dismissed"
        case.teacher_id = case.action = case.due_date = case.recheck_date = case.outcome = None
    case.signal_key = item.signal_key
    case.evidence = item.evidence.model_dump(mode="json")
    db.add(case)
    _write_case(db, user, case, payload.decision, old, {"note": payload.reason} if payload.reason else {})
    return case.id


def list_cases(db: Session, user: User, context: SupportContext):
    _, scope = context_for_staff(db, user, context)
    cases = scoped_cases(db, context, scope).join(Student, Student.id == SupportCase.student_id).outerjoin(
        Teacher, Teacher.id == SupportCase.teacher_id
    ).with_entities(SupportCase, Student, Teacher.full_name)
    if user.role == UserRole.TEACHER:
        teacher_id = user.teacher_profile.id
        roster = {student.id: section for student, section in
                  class_roster(db, context.session_id, context.class_id, context.section_id).all()}
        cases = cases.filter(SupportCase.teacher_id == teacher_id, SupportCase.student_id.in_(roster))
    results = []
    for case, student, name in cases.order_by(SupportCase.id.desc()):
        if user.role == UserRole.TEACHER and (roster[student.id] != case.section_id or
                not scope.covers_subject_for_student(case.class_id, case.section_id, case.subject_id)):
            continue
        results.append(_case_result(case, student, name))
    return results


def _case_for_staff(db: Session, user: User, case_id: int, *, lock=False):
    cases = db.query(SupportCase).filter_by(id=case_id)
    if lock:
        cases = cases.with_for_update().populate_existing()
    case = cases.first()
    if not case:
        raise NotFoundError()
    if user.role == UserRole.COORDINATOR:
        sections = coordinator_sections(db, user.id, case.class_id)
        if sections is not None and case.section_id not in sections:
            raise NotFoundError()
    if user.role == UserRole.TEACHER:
        scope = load_teacher_scope(db, user, case.session_id)
        if not user.teacher_profile or case.teacher_id != user.teacher_profile.id or not scope.covers_subject_for_student(
            case.class_id, case.section_id, case.subject_id
        ):
            raise NotFoundError()
        current = class_roster(db, case.session_id, case.class_id).filter(Student.id == case.student_id).first()
        if not current or current.section_id != case.section_id:
            raise NotFoundError()
    return case


def case_history(db: Session, user: User, case_id: int):
    case = _case_for_staff(db, user, case_id)
    return db.query(AuditLog).filter_by(entity_name="support_case", entity_id=case.id).order_by(
        AuditLog.id.desc()
    ).limit(50).all()


def update_case(db: Session, user: User, case_id: int, payload: CaseUpdate):
    case = _case_for_staff(db, user, case_id, lock=True)
    if case.version != payload.expected_version:
        raise ConflictError(CASE_CHANGED)
    context = SupportContext.model_validate(case, from_attributes=True)
    if payload.event in {"reopen", "reassign"} or user.role == UserRole.COORDINATOR:
        current = class_roster(db, case.session_id, case.class_id).filter(Student.id == case.student_id).first()
        if not current or current.section_id != case.section_id:
            raise ConflictError("The student is no longer in the class and section for this follow-up")
    old = _snapshot(case)
    details = {"note": payload.note}
    if payload.event == "action_taken" and case.status == "assigned":
        case.status = "action_taken"
    elif payload.event == "check_in" and case.status == "action_taken":
        if payload.measure and case.evidence.get(payload.measure) is None:
            raise ValidationError("Choose a measure shown in the original evidence")
        case.status = "checked"
        case.outcome = payload.outcome
        if payload.outcome != "insufficient_evidence":
            details.update(measure=payload.measure, observed=payload.observed, possible=payload.possible)
    elif payload.event == "reopen" and case.status not in ACTIVE_STATUSES:
        teacher_id = _assignee_id(db, user, context, case.section_id, payload.plan.teacher_id)
        _set_plan(case, payload.plan, teacher_id)
    elif payload.event == "reassign" and case.status in ACTIVE_STATUSES:
        if user.role == UserRole.TEACHER:
            raise ForbiddenError("Only administrators and assigned coordinators can reassign a follow-up")
        teacher_id = _assignee_id(db, user, context, case.section_id, payload.teacher_id)
        if teacher_id == case.teacher_id:
            raise ValidationError("Choose a different teacher")
        case.teacher_id = teacher_id
    else:
        raise ConflictError("This action is unavailable for the current follow-up status")
    _write_case(db, user, case, payload.event, old, details)
    return case.id
