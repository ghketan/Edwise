from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


ImportKind = Literal["attendance", "marks"]
REQUIRED_COLUMNS = {"attendance": {"student", "date", "status"}, "marks": {"student", "score"}}
OPTIONAL_COLUMNS = {"attendance": {"notes"}, "marks": {"absent", "notes"}}


class ImportMapping(BaseModel):
    kind: ImportKind
    column_map: dict[str, str]
    date_format: Literal["YYYY-MM-DD", "DD/MM/YYYY", "DD-MM-YYYY"] = "YYYY-MM-DD"

    @model_validator(mode="after")
    def check_columns(self):
        columns = {key: value.strip() for key, value in self.column_map.items() if value.strip()}
        required = REQUIRED_COLUMNS[self.kind]
        if not required <= columns.keys() or columns.keys() - required - OPTIONAL_COLUMNS[self.kind]:
            raise ValueError("Choose a source column for every required field")
        if any(len(value) > 150 for value in columns.values()) or len(set(columns.values())) != len(columns):
            raise ValueError("Source columns must be distinct and at most 150 characters")
        self.column_map = columns
        return self


class ProfileInput(ImportMapping):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)


class ProfileResult(ProfileInput):
    model_config = ConfigDict(from_attributes=True)
    id: int


class ImportTarget(BaseModel):
    session_id: int = Field(gt=0)
    class_id: int = Field(gt=0)
    section_id: int | None = Field(default=None, gt=0)
    subject_id: int | None = Field(default=None, gt=0)
    exam_id: int | None = Field(default=None, gt=0)


class ImportCounts(BaseModel):
    add: int = 0
    update: int = 0
    unchanged: int = 0
    skipped: int = 0
    error: int = 0


class ImportRow(BaseModel):
    line: int
    admission_number: str
    date: str | None = None
    state: Literal["add", "update", "unchanged", "skipped", "error"]
    detail: str
    before: dict | None = None
    after: dict | None = None


class ImportPreview(BaseModel):
    counts: ImportCounts
    rows: list[ImportRow]
    confirmation: str | None = None


class RunResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: ImportKind
    source_name: str
    target: ImportTarget
    counts: ImportCounts
    created_at: datetime
