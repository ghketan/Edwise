import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP
from hashlib import sha256

from sqlalchemy import exists, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from backend.app.core.config import school_today, settings
from backend.app.core.exceptions import ConflictError, NotFoundError, ValidationError
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.institution import AcademicSession, Class, Section, Student
from backend.app.models.term_grading import GradeAdjustment, GradingPolicy, GradingTerm, ReportBatch, TermCard
from backend.app.models.user import User
from backend.app.schemas.term_grading import AdjustmentInput, DraftInput, ModerationInput, PolicyInput, PolicyRules, ReportNote, TermInput
from backend.app.services.academic_context import academic_context, class_roster
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.institution_service import get_class_subjects

ROUNDING = {"half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN, "down": ROUND_DOWN}
EDIT_CONFLICT = "The grading workspace changed. Reload it and review the latest values"


def unmoderated_exam():
    """Student-facing legacy marks and analytics must use issued cards for configured terms."""
    return ~exists().where(GradingTerm.class_id == Exam.class_id, Exam.date >= GradingTerm.start_date,
                           Exam.date <= GradingTerm.end_date)


def _term(db: Session, term_id: int, *, lock=False):
    query = db.query(GradingTerm).filter_by(id=term_id)
    term = query.with_for_update().populate_existing().first() if lock else query.first()
    if term is None:
        raise NotFoundError("Grading term not found")
    return term


def _batch(db: Session, batch_id: int):
    batch = db.query(ReportBatch).filter_by(id=batch_id).with_for_update().populate_existing().first()
    if batch is None:
        raise NotFoundError("Report batch not found")
    return batch


def _write(db: Session, actor, action, entity, row, values, reason=None):
    try:
        db.flush()
        create_audit_entry(db, actor.id, action, entity, row.id, new_values=values, reason=reason)
        db.commit()
    except (StaleDataError, IntegrityError) as exc:
        db.rollback()
        if isinstance(exc, IntegrityError):
            code = getattr(exc.orig, "pgcode", None)
            if code != "23505" and "UNIQUE constraint failed" not in str(exc.orig):
                raise
        raise ConflictError(EDIT_CONFLICT) from exc


def _term_data(term):
    return {"id": term.id, "name": term.name, "class_id": term.class_id,
            "start_date": term.start_date, "end_date": term.end_date}


def _policy_data(policy):
    return {"id": policy.id, "revision": policy.revision, "effective_from": policy.effective_from, **policy.rules}


def _batch_data(batch):
    if batch is None:
        return None
    return {"id": batch.id, "status": batch.status, "revision": batch.revision, "version": batch.version,
            "published_at": batch.published_at, "notes": batch.notes, "section_id": batch.section_key or None}


def terms_for_class(db: Session, class_id: int):
    return [_term_data(term) for term in db.query(GradingTerm).filter_by(class_id=class_id).order_by(GradingTerm.start_date)]


def create_term(db: Session, actor: User, payload: TermInput):
    school_class = db.query(Class).filter_by(id=payload.class_id).with_for_update().first()
    if not school_class:
        raise NotFoundError("Class not found")
    session = db.get(AcademicSession, school_class.session_id)
    if not session.start_date <= payload.start_date <= payload.end_date <= session.end_date:
        raise ValidationError("Term dates must be within the class academic session")
    if db.query(GradingTerm.id).filter(GradingTerm.class_id == payload.class_id,
                                    GradingTerm.start_date <= payload.end_date,
                                    GradingTerm.end_date >= payload.start_date).first():
        raise ConflictError("Term dates overlap an existing term in this class")
    term = GradingTerm(**payload.model_dump())
    db.add(term)
    _write(db, actor, "grading.term_created", "grading_term", term, payload.model_dump(mode="json"))
    return _term_data(term)


def create_policy(db: Session, actor: User, term_id: int, payload: PolicyInput):
    term = _term(db, term_id, lock=True)
    if not term.start_date <= payload.effective_from <= term.end_date:
        raise ValidationError("Policy effective date must be within the term")
    latest = db.query(GradingPolicy).filter_by(term_id=term.id).order_by(GradingPolicy.revision.desc()).first()
    rules = payload.model_dump(mode="json", exclude={"effective_from"})
    policy = GradingPolicy(term_id=term.id, revision=(latest.revision if latest else 0) + 1,
                           effective_from=payload.effective_from, rules=rules)
    db.add(policy)
    _write(db, actor, "grading.policy_created", "grading_term", term,
           {"revision": policy.revision, **payload.model_dump(mode="json")})
    return _policy_data(policy)


def _roster(db: Session, term, section_id):
    school_class = db.get(Class, term.class_id)
    session = academic_context(db, school_class.session_id, school_class.id, section_id)
    roster = {student.id: student for student, effective_section in class_roster(db, session.id, term.class_id, section_id)
              if effective_section == section_id}
    return school_class, session, roster


def adjust_grade(db: Session, actor: User, term_id: int, payload: AdjustmentInput):
    term = _term(db, term_id, lock=True)
    school_class = db.get(Class, term.class_id)
    exam = db.get(Exam, payload.exam_id)
    if not exam or exam.class_id != term.class_id or exam.session_id != school_class.session_id or not (
        term.start_date <= exam.date <= term.end_date
    ):
        raise NotFoundError("Assessment is outside this term")
    roster = class_roster(db, exam.session_id, exam.class_id, exam.section_id)
    if not roster.filter(Student.id == payload.student_id).first():
        raise NotFoundError("Student is outside this assessment roster")
    if payload.score is not None and payload.score > Decimal(str(exam.max_marks)):
        raise ValidationError("Reassessment score exceeds the assessment maximum")
    adjustment = db.query(GradeAdjustment).filter_by(exam_id=exam.id, student_id=payload.student_id).first()
    if payload.kind == "clear":
        if adjustment:
            db.delete(adjustment)
    else:
        if adjustment is None:
            adjustment = GradeAdjustment(exam_id=exam.id, student_id=payload.student_id)
            db.add(adjustment)
        adjustment.kind = payload.kind
        adjustment.score = str(payload.score) if payload.score is not None else None
    _write(db, actor, "grading.adjustment_updated", "grading_term", term,
           payload.model_dump(mode="json", exclude={"reason"}), payload.reason)


def _assessment_input(exam, mark, adjustment, rules):
    original = Decimal(str(mark.score)) if mark and mark.score is not None and not mark.is_absent else None
    score = original
    status = "scored" if score is not None else "absent" if mark and mark.is_absent else "missing"
    if adjustment and adjustment.kind == "exempt":
        status, score = "exempt", None
    elif adjustment and adjustment.kind == "reassessment":
        retake = Decimal(adjustment.score)
        score = max(original, retake) if original is not None and rules.reassessment == "highest" else retake
        status = "reassessed"
    if status == "absent" and rules.absence == "zero":
        score = Decimal(0)
    return {"exam_id": exam.id, "name": exam.name, "date": exam.date.isoformat(), "status": status,
            "score": str(score) if score is not None else None, "original_score": str(original) if original is not None else None,
            "max_marks": str(exam.max_marks), "weight": str(exam.weightage), "mark_version": mark.version if mark else None,
            "adjustment": adjustment.kind if adjustment else None, "reassessment_score": adjustment.score if adjustment else None}


def _subject_result(subject, exam_groups, marks, adjustments, student_id, rules):
    components = []
    missing = []
    total, weight = Decimal(0), Decimal(0)
    for component in rules.components:
        exams = exam_groups.get((subject.id, component.exam_type), [])
        inputs = [_assessment_input(exam, marks.get((exam.id, student_id)), adjustments.get((exam.id, student_id)), rules)
                  for exam in exams]
        if not inputs:
            missing.append({"kind": "assessment", "component": component.exam_type, "exam_id": None, "label": "No assessment configured"})
        for item in inputs:
            if item["status"] == "missing":
                missing.append({"kind": "mark", "component": component.exam_type, "exam_id": item["exam_id"], "label": item["name"]})
        scored = [item for item in inputs if item["score"] is not None]
        percent = None
        if scored:
            denominator = sum(Decimal(item["weight"]) for item in scored)
            percent = sum(Decimal(item["score"]) / Decimal(item["max_marks"]) * Decimal(item["weight"])
                          for item in scored) / denominator * 100
            total += percent * component.weight
            weight += component.weight
        components.append({"exam_type": component.exam_type, "weight": str(component.weight),
                           "percentage": str(percent.quantize(Decimal(".0001"))) if percent is not None else None,
                           "assessments": inputs})
    percentage, grade = None, None
    if not missing and weight:
        percentage = (total / weight).quantize(Decimal(1).scaleb(-rules.decimal_places), rounding=ROUNDING[rules.rounding])
        grade = next(band.label for band in rules.bands if percentage >= band.minimum)
    elif not missing:
        grade = "N/A"
    return {"subject_id": subject.id, "subject_name": subject.name, "percentage": str(percentage) if percentage is not None else None,
            "grade": grade, "components": components, "missing": missing}


def _preview(db: Session, term, section_id, policies, notes):
    school_class, session, roster = _roster(db, term, section_id)
    policy = next((item for item in policies if item.effective_from <= min(school_today(), term.end_date)), None)
    if policy is None:
        return None
    rules = PolicyRules.model_validate(policy.rules)
    section = db.get(Section, section_id) if section_id else None
    header = {"school_name": settings.SCHOOL_NAME or "Edwise", "session_name": session.name, "class_name": school_class.name,
              "section_name": section.name if section else None, "term_name": term.name, "term_start": term.start_date.isoformat(),
              "term_end": term.end_date.isoformat(), "policy_revision": policy.revision}
    subjects = sorted(get_class_subjects(db, school_class.id), key=lambda subject: (subject.name, subject.id))
    exams = db.query(Exam).filter(Exam.class_id == term.class_id, Exam.session_id == session.id,
                                  Exam.date.between(term.start_date, term.end_date),
                                  or_(Exam.section_id.is_(None), Exam.section_id == section_id)).order_by(Exam.date, Exam.id).all()
    exam_groups = defaultdict(list)
    types = {component.exam_type for component in rules.components}
    for exam in exams:
        exam_type = (exam.exam_type or "exam").strip().casefold()
        if exam_type in types:
            exam_groups[exam.subject_id, exam_type].append(exam)
    exam_ids = [exam.id for group in exam_groups.values() for exam in group]
    marks = {(mark.exam_id, mark.student_id): mark for mark in db.query(Mark).filter(
        Mark.exam_id.in_(exam_ids), Mark.student_id.in_(roster))}
    adjustments = {(item.exam_id, item.student_id): item for item in db.query(GradeAdjustment).filter(
        GradeAdjustment.exam_id.in_(exam_ids), GradeAdjustment.student_id.in_(roster))}
    attendance = defaultdict(Counter)
    for student_id, status in db.query(AttendanceRecord.student_id, AttendanceRecord.status).filter(
        AttendanceRecord.class_id == term.class_id, AttendanceRecord.session_id == session.id,
        AttendanceRecord.student_id.in_(roster), AttendanceRecord.date.between(term.start_date, term.end_date),
        or_(AttendanceRecord.section_id.is_(None), AttendanceRecord.section_id == section_id),
    ):
        attendance[student_id][status] += 1

    cards, missing = [], []
    for student in sorted(roster.values(), key=lambda pupil: (pupil.full_name.casefold(), pupil.id)):
        results = [_subject_result(subject, exam_groups, marks, adjustments, student.id, rules) for subject in subjects]
        for result in results:
            missing.extend({"student_id": student.id, "student_name": student.full_name,
                            "subject": result["subject_name"], **item} for item in result["missing"])
        note = notes.get(str(student.id), {})
        cards.append({**header, "student_id": student.id, "student_name": student.full_name,
                      "admission_number": student.admission_number, "synthetic": student.is_synthetic,
                      "subjects": results, "attendance": {status: attendance[student.id][status]
                                                             for status in ("present", "late", "absent", "excused")},
                      "remarks": note.get("remarks", ""), "next_steps": note.get("next_steps", "")})
    fingerprint = sha256(json.dumps([policy.id, cards], sort_keys=True).encode()).hexdigest()
    return {"policy_id": policy.id, "policy_revision": policy.revision, "digest": fingerprint, "cards": cards, "missing": missing,
            "ready": bool(cards and subjects and not missing)}


def _policies(db: Session, term_id):
    return db.query(GradingPolicy).filter_by(term_id=term_id).order_by(GradingPolicy.effective_from.desc(),
                                                                     GradingPolicy.revision.desc()).all()


def workspace(db: Session, term_id: int, section_id):
    term = _term(db, term_id)
    policies = _policies(db, term.id)
    batch = db.query(ReportBatch).filter_by(term_id=term.id, section_key=section_id or 0).order_by(ReportBatch.revision.desc()).first()
    school_class = db.get(Class, term.class_id)
    academic_context(db, school_class.session_id, school_class.id, section_id)
    preview = _preview(db, term, section_id, policies, batch.notes if batch else {})
    return {"term": _term_data(term), "policies": [_policy_data(policy) for policy in policies],
            "batch": _batch_data(batch), "preview": preview}


def create_draft(db: Session, actor: User, term_id: int, payload: DraftInput):
    term = _term(db, term_id, lock=True)
    _, _, roster = _roster(db, term, payload.section_id)
    if not roster:
        raise ValidationError("The selected section has no students in this term")
    key = payload.section_id or 0
    latest = db.query(ReportBatch).filter_by(term_id=term.id, section_key=key).order_by(ReportBatch.revision.desc()).first()
    if latest and latest.status != "published":
        raise ConflictError("There is already a batch in moderation for this term and section")
    if latest and not payload.reason:
        raise ValidationError("A correction to a published report requires a reason")
    batch = ReportBatch(term_id=term.id, section_key=key, revision=(latest.revision if latest else 0) + 1,
                        status="draft", notes=latest.notes if latest else {})
    db.add(batch)
    _write(db, actor, "report_card.draft_created", "report_batch", batch, {"revision": batch.revision}, payload.reason)
    return _batch_data(batch)


def set_report_note(db: Session, actor: User, batch_id: int, payload: ReportNote):
    batch = _batch(db, batch_id)
    if batch.version != payload.expected_version or batch.status != "draft":
        raise ConflictError(EDIT_CONFLICT)
    _, _, roster = _roster(db, _term(db, batch.term_id), batch.section_key or None)
    if payload.student_id not in roster:
        raise NotFoundError("Student is outside this report batch")
    batch.notes = {**batch.notes, str(payload.student_id): {"remarks": payload.remarks, "next_steps": payload.next_steps}}
    _write(db, actor, "report_card.note_saved", "report_batch", batch, {"student_id": payload.student_id})
    return _batch_data(batch)


def moderate(db: Session, actor: User, batch_id: int, payload: ModerationInput):
    batch = _batch(db, batch_id)
    transitions = {"submit": {"draft": "submitted"}, "approve": {"submitted": "approved"},
                   "publish": {"approved": "published"}, "return": {"submitted": "draft", "approved": "draft"}}
    status = transitions[payload.event].get(batch.status)
    if batch.version != payload.expected_version or status is None:
        raise ConflictError(EDIT_CONFLICT)
    if payload.event == "return":
        if not payload.reason:
            raise ValidationError("Provide a reason for returning the batch to draft")
        db.query(TermCard).filter_by(batch_id=batch.id).delete()
        batch.policy_id = batch.source_digest = batch.school_name = None
    else:
        term = _term(db, batch.term_id)
        preview = _preview(db, term, batch.section_key or None, _policies(db, term.id), batch.notes)
        if preview is None or not preview["ready"]:
            raise ConflictError("Complete the grading policy, assessments and missing marks checklist before continuing")
        if payload.event == "submit":
            if payload.preview_digest != preview["digest"]:
                raise ConflictError(EDIT_CONFLICT)
            batch.policy_id = preview["policy_id"]
            batch.source_digest = preview["digest"]
            batch.school_name = preview["cards"][0]["school_name"]
            db.add_all(TermCard(batch_id=batch.id, student_id=card["student_id"], snapshot=card) for card in preview["cards"])
        elif batch.source_digest != preview["digest"]:
            raise ConflictError("Grading inputs changed after submission. Return the batch to draft and submit again")
        if payload.event == "publish":
            batch.published_at = datetime.now(timezone.utc)
    batch.status = status
    _write(db, actor, f"report_card.{status}", "report_batch", batch,
           {"status": status, "revision": batch.revision, "policy_id": batch.policy_id}, payload.reason)
    return _batch_data(batch)
