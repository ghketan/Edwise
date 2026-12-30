from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TermInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    class_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def date_order(self):
        if self.end_date < self.start_date:
            raise ValueError("Term end date must be on or after its start date")
        return self


class GradeComponent(BaseModel):
    exam_type: str = Field(min_length=1, max_length=50)
    weight: Decimal = Field(gt=0, le=100, decimal_places=4, allow_inf_nan=False)

    @field_validator("exam_type")
    @classmethod
    def normalize_exam_type(cls, value):
        cleaned = value.strip().casefold()
        if not cleaned:
            raise ValueError("Enter an exam type")
        return cleaned


class GradeBand(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=20)
    minimum: Decimal = Field(ge=0, le=100, decimal_places=4, allow_inf_nan=False)


class PolicyRules(BaseModel):
    components: list[GradeComponent] = Field(min_length=1, max_length=20)
    bands: list[GradeBand] = Field(min_length=1, max_length=30)
    rounding: Literal["half_up", "half_even", "down"] = "half_up"
    decimal_places: int = Field(default=1, ge=0, le=4)
    absence: Literal["zero", "exclude"] = "zero"
    reassessment: Literal["highest", "replace"] = "highest"

    @model_validator(mode="after")
    def validate_policy(self):
        types = {component.exam_type for component in self.components}
        if len(types) != len(self.components) or sum(component.weight for component in self.components) != 100:
            raise ValueError("Component exam types must be unique and their weights must total 100")
        thresholds = {band.minimum for band in self.bands}
        if 0 not in thresholds or len(thresholds) != len(self.bands) or len({band.label for band in self.bands}) != len(self.bands):
            raise ValueError("Grade labels and thresholds must be unique, with a threshold at zero")
        self.bands.sort(key=lambda band: band.minimum, reverse=True)
        return self


class PolicyInput(PolicyRules):
    effective_from: date


class AdjustmentInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    exam_id: int = Field(gt=0)
    student_id: int = Field(gt=0)
    kind: Literal["exempt", "reassessment", "clear"]
    score: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=4, allow_inf_nan=False)
    reason: str = Field(min_length=5, max_length=255)

    @model_validator(mode="after")
    def score_matches_kind(self):
        if (self.kind == "reassessment") != (self.score is not None):
            raise ValueError("Enter a reassessment score only for a reassessment")
        return self


class DraftInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    section_id: int | None = Field(default=None, gt=0)
    reason: str | None = Field(default=None, min_length=5, max_length=255)


class ModerationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    event: Literal["submit", "approve", "publish", "return"]
    expected_version: int = Field(gt=0)
    preview_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    reason: str | None = Field(default=None, min_length=5, max_length=255)


class ReportNote(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    student_id: int = Field(gt=0)
    expected_version: int = Field(gt=0)
    remarks: str = Field(default="", max_length=500)
    next_steps: str = Field(default="", max_length=500)


class GuardianVerification(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    admission_number: str = Field(min_length=1, max_length=50)
    relationship: Literal["parent", "legal_guardian", "approved_caregiver"]
    verified: Literal[True]


class GuardianRevocation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    reason: str = Field(min_length=5, max_length=255)
