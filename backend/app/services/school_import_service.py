import csv
import io
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from pathlib import PurePath
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.core.config import school_today
from backend.app.core.exceptions import ConflictError, EdwiseException, NotFoundError, ValidationError
from backend.app.models.academics import AttendanceRecord, Exam, Mark
from backend.app.models.institution import Student
from backend.app.models.student_support import SchoolImportProfile, SchoolImportRun
from backend.app.schemas.academics import AttendanceBulkSave, AttendanceEntry, MarkEntry, MarksBulkSave
from backend.app.schemas.school_imports import ImportCounts, ImportMapping, ImportPreview, ImportRow, ImportTarget
from backend.app.services.academic_context import academic_context, class_roster
from backend.app.services.academics_service import normalize_reason, save_attendance, save_marks
from backend.app.services.audit_service import create_audit_entry

MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLUMNS = 100
MAX_WORKBOOK_BYTES = 20 * 1024 * 1024
DATE_FORMATS = {"YYYY-MM-DD": "%Y-%m-%d", "DD/MM/YYYY": "%d/%m/%Y", "DD-MM-YYYY": "%d-%m-%Y"}
ATTENDANCE_STATUSES = {
    "p": "present", "present": "present", "a": "absent", "absent": "absent",
    "l": "late", "late": "late", "e": "excused", "excused": "excused",
}
TRUE_VALUES = {"1", "true", "yes", "y", "absent", "a"}
FALSE_VALUES = {"", "0", "false", "no", "n", "present", "p"}
FORMULA = object()


def digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _worksheet_value(cell):
    if cell.data_type == "f":
        return FORMULA
    if isinstance(cell.value, int) and not isinstance(cell.value, bool):
        # A common school workbook format displays numeric admission IDs with leading zeroes.
        if cell.number_format and set(cell.number_format) == {"0"}:
            return str(cell.value).zfill(min(len(cell.number_format), 50))
    return cell.value


def _spreadsheet_rows(filename: str, content: bytes):
    ext = PurePath(filename).suffix.lower()
    if ext == ".csv":
        try:
            yield from csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ValidationError("Upload a well-formed, comma-separated UTF-8 CSV file") from exc
    elif ext == ".xlsx":
        try:
            with ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                if len(entries) > 500 or sum(info.file_size for info in entries) > MAX_WORKBOOK_BYTES:
                    raise ValidationError("Workbook is too large. Export the required sheet as CSV")
            workbook = load_workbook(io.BytesIO(content), read_only=True, keep_links=False)
            try:
                if not workbook.worksheets:
                    raise ValidationError("Workbook does not contain a worksheet")
                sheet = workbook.worksheets[0]
                if sheet.max_column and sheet.max_column > MAX_COLUMNS:
                    raise ValidationError(f"Use a worksheet with at most {MAX_COLUMNS} columns")
                sheet.reset_dimensions()
                for row in sheet.iter_rows(max_col=MAX_COLUMNS + 1):
                    values = [_worksheet_value(cell) for cell in row]
                    while values and values[-1] is None:
                        values.pop()
                    if len(values) > MAX_COLUMNS:
                        raise ValidationError(f"Use a worksheet with at most {MAX_COLUMNS} columns")
                    yield values
            finally:
                workbook.close()
        except (BadZipFile, InvalidFileException, ParseError, KeyError, ValueError, OSError, RuntimeError) as exc:
            raise ValidationError("Upload a readable .xlsx workbook") from exc
    else:
        raise ValidationError("Choose a .csv or .xlsx file")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def file_headers(filename: str, content: bytes) -> list[str]:
    rows = _spreadsheet_rows(filename, content)
    try:
        fields = next(rows, [])
    finally:
        rows.close()
    headers = [_text(field) for field in fields]
    named_headers = [header for header in headers if header]
    if not named_headers or FORMULA in fields:
        raise ValidationError("The first row must contain column names")
    if len(headers) > MAX_COLUMNS or any(len(header) > 150 for header in headers):
        raise ValidationError("Use at most 100 columns and headers of at most 150 characters")
    if len(set(named_headers)) != len(named_headers):
        raise ValidationError("Column names must be unique")
    return headers


def get_profile(db: Session, profile_id: int) -> SchoolImportProfile:
    profile = db.get(SchoolImportProfile, profile_id)
    if not profile:
        raise NotFoundError("Import mapping not found")
    return profile


@dataclass
class Change:
    row: ImportRow
    student_id: int
    section_id: int | None
    when: date | None
    version: int


@dataclass
class ImportPlan:
    preview: ImportPreview
    changes: list[Change]


def _attendance_date(value, date_format: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(_text(value), DATE_FORMATS[date_format]).date()
    except ValueError as exc:
        raise ValueError(f"Use a valid {date_format} attendance date") from exc


def _mark_values(values: dict, exam: Exam) -> dict | None:
    raw = _text(values["score"])
    absent = _text(values.get("absent")).lower()
    if absent not in TRUE_VALUES | FALSE_VALUES:
        raise ValueError("Use yes or no in the absence column")
    score_is_absent = raw.lower() in {"a", "ab", "absent"}
    if score_is_absent and absent and absent in FALSE_VALUES:
        raise ValueError("The score and absence columns disagree")
    is_absent = absent in TRUE_VALUES or score_is_absent
    if is_absent:
        if raw and not score_is_absent:
            raise ValueError("An absent student cannot also have a score")
        return {"score": None, "is_absent": True}
    if not raw:
        return None
    try:
        score = float(raw)
    except ValueError as exc:
        raise ValueError("Score must be a number or marked absent") from exc
    if not math.isfinite(score) or not 0 <= score <= exam.max_marks:
        raise ValueError(f"Score must be between 0 and {exam.max_marks:g}")
    return {"score": score, "is_absent": False}


def import_source(target: ImportTarget, mapping: ImportMapping, filename: str, content: bytes, profile_id) -> str:
    return digest([target.model_dump(), mapping.model_dump(), PurePath(filename).suffix.lower(),
                   sha256(content).hexdigest(), profile_id])


def plan_import(db: Session, filename: str, content: bytes, target: ImportTarget,
                mapping: ImportMapping, source_digest: str) -> ImportPlan:
    exam = None
    if mapping.kind == "marks":
        if target.exam_id is None or target.subject_id is not None:
            raise ValidationError("Choose one exam for a marks import")
        exam = db.get(Exam, target.exam_id)
        if not exam or (exam.class_id, exam.session_id) != (target.class_id, target.session_id):
            raise NotFoundError("Exam not found in this class and session")
        if exam.section_id is not None and target.section_id not in (None, exam.section_id):
            raise ValidationError("The selected exam belongs to a different section")
    elif target.subject_id is None or target.exam_id is not None:
        raise ValidationError("Choose one subject for an attendance import")

    exam_section = exam.section_id if exam else None
    section_id = exam_section if exam_section is not None else target.section_id
    session = academic_context(db, target.session_id, target.class_id, section_id, target.subject_id)
    headers = file_headers(filename, content)
    if missing := set(mapping.column_map.values()) - set(headers):
        raise ValidationError("Mapped columns missing from file: " + ", ".join(sorted(missing)))
    positions = {key: headers.index(name) for key, name in mapping.column_map.items()}
    rows = _spreadsheet_rows(filename, content)
    next(rows)
    try:
        data = []
        for line, row in enumerate(rows, start=2):
            if line > MAX_ROWS + 1:
                raise ValidationError(f"Use at most {MAX_ROWS} data rows per file")
            if not any(value is FORMULA or _text(value) for value in row):
                continue
            if len(row) > len(headers) and any(value is not None and value != "" for value in row[len(headers):]):
                raise ValidationError(f"Row {line} has values outside the named columns")
            values = {key: row[index] if index < len(row) else None for key, index in positions.items()}
            data.append((line, values))
    finally:
        rows.close()
    if not data:
        raise ValidationError("File has no data rows")

    admissions = {_text(values["student"]) for _, values in data if values["student"] is not FORMULA}
    roster = {student.admission_number: (student.id, section) for student, section in
              class_roster(db, target.session_id, target.class_id, section_id)
              .filter(Student.admission_number.in_(admissions)).all()}
    student_ids = {student_id for student_id, _ in roster.values()}
    if exam:
        current = {(row.student_id, None): row for row in db.query(Mark).filter(
            Mark.exam_id == exam.id, Mark.student_id.in_(student_ids)
        )}
    else:
        current = {(row.student_id, row.date): row for row in db.query(AttendanceRecord).filter(
            AttendanceRecord.session_id == session.id, AttendanceRecord.subject_id == target.subject_id,
            AttendanceRecord.student_id.in_(student_ids),
        )}

    preview_rows = []
    changes = []
    counts = ImportCounts()
    seen = set()
    today = school_today()
    for line, values in data:
        admission = "" if values["student"] is FORMULA else _text(values["student"])[:150]
        row = ImportRow(line=line, admission_number=admission, state="error", detail="")
        try:
            if FORMULA in values.values():
                raise ValueError("Replace formulas with values in mapped columns")
            if admission not in roster:
                raise ValueError("Admission number is missing or outside the selected roster")
            student_id, student_section = roster[admission]
            when = None
            if not exam:
                when = _attendance_date(values["date"], mapping.date_format)
                row.date = when.isoformat()
                if not session.start_date <= when <= min(today, session.end_date):
                    raise ValueError("Attendance date is outside the school session or in the future")
            key = (student_id, when)
            if key in seen:
                raise ValueError("Duplicate student and date or exam in the file")
            seen.add(key)
            existing = current.get(key)
            if exam:
                row.before = ({"score": existing.score, "is_absent": existing.is_absent,
                               "remarks": existing.remarks} if existing else None)
                row.after = _mark_values(values, exam)
                if row.after is not None:
                    row.after["remarks"] = existing.remarks if existing else None
            else:
                if existing and (existing.class_id != target.class_id or
                                 existing.section_id not in (None, student_section)):
                    raise ValueError("Existing attendance belongs to a different class or section")
                status = ATTENDANCE_STATUSES.get(_text(values["status"]).lower())
                if status is None:
                    raise ValueError("Use present, absent, late or excused (P, A, L or E)")
                row.before = {"status": existing.status, "notes": existing.notes} if existing else None
                row.after = {"status": status, "notes": existing.notes if existing else None}
            if row.after is None:
                row.state, row.detail = "skipped", "Blank score leaves the mark as it is"
            else:
                if "notes" in values:
                    notes = _text(values["notes"])
                    if len(notes) > 255:
                        raise ValueError("Notes must be at most 255 characters")
                    row.after["remarks" if exam else "notes"] = notes or None
                if row.before == row.after:
                    row.state, row.detail = "unchanged", "Already matches"
                else:
                    row.state = "update" if existing else "add"
                    row.detail = "Replace existing values" if existing else "Create record"
                    changes.append(Change(row, student_id, student_section, when, existing.version if existing else 0))
        except ValueError as exc:
            row.detail = str(exc)
        setattr(counts, row.state, getattr(counts, row.state) + 1)
        preview_rows.append(row)
    confirmation = None
    if not counts.error:
        operations = [(change.student_id, change.section_id, change.version, change.row.model_dump())
                      for change in changes]
        confirmation = digest([source_digest, operations])
    return ImportPlan(ImportPreview(counts=counts, rows=preview_rows, confirmation=confirmation), changes)


def apply_import(db: Session, filename: str, content: bytes, target: ImportTarget, mapping: ImportMapping,
                 source_digest: str, source_name: str, confirmation: str, user_id: int, reason: str):
    previous = db.query(SchoolImportRun).filter_by(confirmation=confirmation, source_digest=source_digest).first()
    if previous:
        return previous
    plan = plan_import(db, filename, content, target, mapping, source_digest)
    if plan.preview.confirmation != confirmation:
        raise ConflictError("File, mapping or school records changed. Preview the import again")
    reason = normalize_reason(reason, required=True, default="")
    run = SchoolImportRun(confirmation=confirmation, source_name=source_name, source_digest=source_digest,
                          session_id=target.session_id, class_id=target.class_id, actor_id=user_id,
                          kind=mapping.kind, target=target.model_dump(), counts=plan.preview.counts.model_dump())
    db.add(run)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        previous = db.query(SchoolImportRun).filter_by(confirmation=confirmation, source_digest=source_digest).first()
        if previous:
            return previous
        raise

    try:
        if mapping.kind == "marks" and plan.changes:
            entries = [MarkEntry(student_id=change.student_id, expected_version=change.version, **change.row.after)
                       for change in plan.changes]
            save_marks(db, MarksBulkSave(exam_id=target.exam_id, entries=entries, reason=reason),
                       user_id=user_id, commit=False)
        elif plan.changes:
            groups = defaultdict(list)
            for change in plan.changes:
                groups[change.when, change.section_id].append(AttendanceEntry(
                    student_id=change.student_id, expected_versions={target.subject_id: change.version}, **change.row.after
                ))
            for (when, section), entries in sorted(groups.items(), key=lambda pair: (pair[0][0], pair[0][1] or 0)):
                batch = AttendanceBulkSave(
                    session_id=target.session_id, class_id=target.class_id, section_id=section,
                    subject_id=target.subject_id, date=when, entries=entries, reason=reason,
                )
                save_attendance(db, batch, user_id=user_id, commit=False)
        create_audit_entry(db, user_id, "school_import.applied", "school_import", run.id,
                           new_values={"source": source_name, "target": run.target, "counts": run.counts}, reason=reason)
        db.commit()
    except (EdwiseException, SQLAlchemyError):
        db.rollback()
        raise
    return run
