from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.core.config import get_school_timezone, school_today
from backend.app.core.exceptions import ValidationError
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.audit import AuditLog
from backend.app.models.institution import Class, Section, Student, Subject, Teacher
from backend.app.models.student_support import SupportCase
from backend.app.models.user import User
from backend.app.schemas.student_support import CaseStatus, ReviewEvidence, SupportContext
from backend.app.services.academic_context import class_roster
from backend.app.services.student_support_service import ACTIVE_STATUSES, context_for_staff, scoped_cases


class WeeklyQuery(SupportContext):
    week_end: date | None = None


class WeeklyMetric(BaseModel):
    label: str
    current: int
    previous: int


class WeeklyCase(BaseModel):
    id: int
    student_name: str
    admission_number: str
    section_name: str | None
    teacher_name: str | None
    status: CaseStatus
    deadline: date | None
    overdue: bool
    activity: list[str]
    evidence: ReviewEvidence


class WeeklyWindow(BaseModel):
    start: date
    end: date
    cases: list[WeeklyCase] = Field(default_factory=list)


class WeeklyReview(BaseModel):
    session_name: str
    class_name: str
    section_names: list[str]
    subject_name: str
    timezone: str
    roster_size: int
    synthetic: bool
    current: WeeklyWindow
    previous: WeeklyWindow
    metrics: list[WeeklyMetric] = Field(default_factory=list)
    notes: list[str]


METRIC_LABELS = {
    "reviewed": "Cases reviewed",
    "followed_up": "Cases with an action recorded",
    "checked": "Cases with a check-in recorded",
    "open": "Open at week end",
    "overdue": "Overdue at week end",
    "attendance": "Students with a counted attendance record",
    "marks": "Students with a scored assessment",
}
EVENT_LABELS = {
    "support.assign": "Assigned", "support.dismiss": "Dismissed", "support.action_taken": "Action recorded",
    "support.check_in": "Check-in recorded", "support.reopen": "Reopened", "support.reassign": "Reassigned",
}
STATUS_LABELS = {"assigned": "Assigned", "action_taken": "Awaiting check-in", "checked": "Checked", "dismissed": "Dismissed"}
REPORT_NOTES = (
    "Activity counts distinct cases with a recorded event in each week. Open and overdue reflect the last recorded status at each week end.",
    "Coverage uses the current active roster. Attendance counts present, late or absent entries. Marks count scored assessments by exam date.",
)


def _source_coverage(db: Session, query: WeeklyQuery, roster: dict, window: WeeklyWindow):
    if not roster:
        return 0, 0
    attendance_rows = db.query(AttendanceRecord.student_id, AttendanceRecord.section_id).filter(
        AttendanceRecord.session_id == query.session_id, AttendanceRecord.class_id == query.class_id,
        AttendanceRecord.subject_id == query.subject_id, AttendanceRecord.student_id.in_(roster),
        AttendanceRecord.date.between(window.start, window.end), AttendanceRecord.status.in_(("present", "late", "absent")),
    ).distinct()
    mark_rows = db.query(Mark.student_id, Exam.section_id).join(Exam, Exam.id == Mark.exam_id).filter(
        Exam.session_id == query.session_id, Exam.class_id == query.class_id, Exam.subject_id == query.subject_id,
        Exam.date.between(window.start, window.end), Mark.student_id.in_(roster), Mark.is_absent.is_(False),
        Mark.score.is_not(None),
    ).distinct()
    return tuple(len({student_id for student_id, section in rows if section in (None, roster[student_id])})
                 for rows in (attendance_rows, mark_rows))


def _case_snapshot(db: Session, case_ids, lower, upper):
    events = db.query(AuditLog).filter(AuditLog.entity_name == "support_case", AuditLog.entity_id.in_(case_ids),
                                      AuditLog.action.in_(EVENT_LABELS))
    rank = func.row_number().over(partition_by=AuditLog.entity_id, order_by=(AuditLog.timestamp.desc(), AuditLog.id.desc()))
    prior = events.filter(AuditLog.timestamp < lower).with_entities(AuditLog.id, rank.label("rank")).subquery()
    baseline = events.join(prior, prior.c.id == AuditLog.id).filter(prior.c.rank == 1).all()
    selected = events.filter(AuditLog.timestamp >= lower, AuditLog.timestamp < upper).order_by(
        AuditLog.timestamp, AuditLog.id
    ).all()
    return {event.entity_id: event for event in baseline}, selected


def _summarize_window(window: WeeklyWindow, events: list, last_event: dict, students, teachers, sections):
    by_case = defaultdict(set)
    for event in events:
        last_event[event.entity_id] = event
        by_case[event.entity_id].add(event.action)
    metrics = dict.fromkeys(METRIC_LABELS, 0)
    for case_id, event in last_event.items():
        values = event.new_values or {}
        status = values.get("status")
        if status not in STATUS_LABELS:
            continue
        actions = by_case.get(case_id, set())
        active = status in ACTIVE_STATUSES
        if not actions and not active:
            continue
        due = values.get("due_date" if status == "assigned" else "recheck_date") if active else None
        deadline = date.fromisoformat(due) if due else None
        overdue = bool(deadline and deadline < window.end)
        metrics["reviewed"] += int(bool(actions & {"support.assign", "support.dismiss"}))
        metrics["followed_up"] += int("support.action_taken" in actions)
        metrics["checked"] += int("support.check_in" in actions)
        metrics["open"] += int(active)
        metrics["overdue"] += int(overdue)
        student, section_id = students[case_id]
        window.cases.append(WeeklyCase(
            id=case_id, student_name=student.full_name, admission_number=student.admission_number,
            section_name=sections.get(section_id), teacher_name=teachers.get(values.get("teacher_id")),
            status=status, deadline=deadline, overdue=overdue,
            activity=[label for action, label in EVENT_LABELS.items() if action in actions], evidence=values["evidence"],
        ))
    window.cases.sort(key=lambda row: (not row.overdue, row.student_name.casefold(), row.id))
    return metrics


def weekly_review(db: Session, user: User, query: WeeklyQuery) -> WeeklyReview:
    session, scope = context_for_staff(db, user, query)
    school_tz = get_school_timezone()
    latest = min(school_today(), session.end_date)
    end = query.week_end or latest
    if not session.start_date <= end <= latest:
        raise ValidationError("Week end must be within the academic session and on or before today")
    current = WeeklyWindow(start=end - timedelta(days=6), end=end)
    previous = WeeklyWindow(start=end - timedelta(days=13), end=end - timedelta(days=7))

    def midnight(day):
        return datetime.combine(day, time.min, tzinfo=school_tz).astimezone(timezone.utc)

    lower, split, upper = (midnight(day) for day in (previous.start, current.start, current.end + timedelta(days=1)))
    cases = scoped_cases(db, query, scope)
    students = {case.id: (student, case.section_id) for case, student in cases.join(
        Student, Student.id == SupportCase.student_id
    ).add_entity(Student)}
    # Keep all historical case lookups inside the selected scope.
    last_event, events = _case_snapshot(db, list(students), lower, upper)
    teacher_ids = {event.new_values.get("teacher_id") for event in [*last_event.values(), *events] if event.new_values}
    teachers = dict(db.query(Teacher.id, Teacher.full_name).filter(Teacher.id.in_(teacher_ids)).all())

    section_query = db.query(Section).filter_by(class_id=query.class_id)
    if query.section_id is not None:
        section_query = section_query.filter(Section.id == query.section_id)
    sections = {section.id: section.name for section in section_query.order_by(Section.name)
                if scope.covers_subject_for_student(query.class_id, section.id, query.subject_id)}
    section_names = list(sections.values())
    if query.section_id is None and scope.covers_subject_for_student(query.class_id, None, query.subject_id):
        section_names.append("Students without a section")

    roster = {}
    synthetic = any(student.is_synthetic for student, _ in students.values())
    for student, section_id in class_roster(db, query.session_id, query.class_id, query.section_id):
        if scope.covers_subject_for_student(query.class_id, section_id, query.subject_id):
            roster[student.id] = section_id
            synthetic = synthetic or student.is_synthetic

    prior_events, current_events = [], []
    for event in events:
        timestamp = event.timestamp if event.timestamp.tzinfo else event.timestamp.replace(tzinfo=timezone.utc)
        (prior_events if timestamp < split else current_events).append(event)
    metrics_before = _summarize_window(previous, prior_events, last_event, students, teachers, sections)
    metrics_now = _summarize_window(current, current_events, last_event, students, teachers, sections)
    for window, metrics in ((previous, metrics_before), (current, metrics_now)):
        metrics["attendance"], metrics["marks"] = _source_coverage(db, query, roster, window)

    return WeeklyReview(session_name=session.name, class_name=db.get(Class, query.class_id).name,
                        section_names=section_names, subject_name=db.get(Subject, query.subject_id).name,
                        timezone=str(school_tz), roster_size=len(roster), synthetic=synthetic, current=current,
                        previous=previous, notes=list(REPORT_NOTES), metrics=[WeeklyMetric(label=label, current=metrics_now[key],
                                                                 previous=metrics_before[key])
                                                    for key, label in METRIC_LABELS.items()])
