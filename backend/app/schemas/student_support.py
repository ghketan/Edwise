from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SupportContext(BaseModel):
    session_id: int = Field(gt=0)
    class_id: int = Field(gt=0)
    subject_id: int = Field(gt=0)
    section_id: int | None = Field(default=None, gt=0)


class ReviewQuery(SupportContext):
    as_of: date | None = None
    days: int = Field(default=45, ge=7, le=120)
    attendance_below: float = Field(default=80, gt=0, le=100)
    min_attendance: int = Field(default=5, ge=1, le=60)
    marks_drop: float = Field(default=10, gt=0, le=100)


CaseStatus = Literal["assigned", "action_taken", "checked", "dismissed"]
Outcome = Literal["improved", "unchanged", "needs_support", "insufficient_evidence"]


class AttendanceFact(BaseModel):
    id: int
    date: date
    status: str
    updated_at: datetime


class MarkFact(BaseModel):
    exam_id: int
    mark_id: int
    date: date
    name: str
    score: float
    max_marks: float
    updated_at: datetime


class AttendanceEvidence(BaseModel):
    attended: int
    recorded: int
    expected: int
    excused: int
    rate: float
    threshold: float
    minimum: int
    records: list[AttendanceFact]


class MarksEvidence(BaseModel):
    assessment_type: str
    drop_points: float
    threshold: float
    records: list[MarkFact]


class ReviewEvidence(BaseModel):
    start_date: date
    end_date: date
    attendance: AttendanceEvidence | None = None
    marks: MarksEvidence | None = None


class ReviewItem(BaseModel):
    student_id: int
    student_name: str
    admission_number: str
    section_id: int | None
    signal_key: str
    evidence: ReviewEvidence
    case_status: CaseStatus | None = None
    case_version: int = 0
    actionable: bool = True
    attendance_limited: bool
    marks_limited: bool


class ReviewQueue(BaseModel):
    today: date
    start_date: date
    end_date: date
    students_reviewed: int = 0
    limited_attendance: int = 0
    limited_marks: int = 0
    items: list[ReviewItem] = Field(default_factory=list)


class FollowUpPlan(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    teacher_id: int | None = Field(default=None, gt=0)
    action: str = Field(min_length=1, max_length=500)
    due_date: date
    recheck_date: date

    @model_validator(mode="after")
    def validate_dates(self):
        if self.recheck_date < self.due_date:
            raise ValueError("Recheck date must be on or after the action due date")
        return self


class ReviewDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    query: ReviewQuery
    student_id: int = Field(gt=0)
    signal_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_version: int = Field(ge=0)
    decision: Literal["assign", "dismiss"]
    plan: FollowUpPlan | None = None
    reason: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def require_details(self):
        if self.decision == "assign" and self.plan is None:
            raise ValueError("Add an action, owner and dates for this follow-up")
        if self.decision == "dismiss" and (not self.reason or self.plan is not None):
            raise ValueError("Give a reason for dismissing this review item")
        return self


class CaseUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    event: Literal["action_taken", "check_in", "reopen", "reassign"]
    expected_version: int = Field(gt=0)
    note: str = Field(min_length=1, max_length=500)
    outcome: Outcome | None = None
    observed: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    possible: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    measure: Literal["attendance", "marks"] | None = None
    plan: FollowUpPlan | None = None
    teacher_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_details(self):
        if self.event == "check_in":
            if self.outcome is None:
                raise ValueError("Choose a check-in outcome")
            if self.outcome != "insufficient_evidence":
                if self.measure is None or self.observed is None or self.possible is None:
                    raise ValueError("Choose a measure and enter the observed and possible amounts")
                if self.observed > self.possible:
                    raise ValueError("Observed amount cannot exceed the possible amount")
        if self.event == "reopen" and self.plan is None:
            raise ValueError("Enter a new follow-up plan")
        if self.event == "reassign" and self.teacher_id is None:
            raise ValueError("Choose the new teacher")
        return self


class CaseResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    version: int
    student_id: int
    student_name: str
    admission_number: str
    section_id: int | None
    teacher_id: int | None
    teacher_name: str | None
    status: CaseStatus
    action: str | None
    due_date: date | None
    recheck_date: date | None
    outcome: Outcome | None
    evidence: ReviewEvidence
    overdue: bool


class CaseEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    action: str
    timestamp: datetime
    new_values: dict


class Assignee(BaseModel):
    id: int
    full_name: str
    section_id: int | None
