from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from backend.app.core.security import validate_password_policy


# Academic Session
class AcademicSessionBase(BaseModel):
    name: str
    start_date: date
    end_date: date
    is_active: bool = False


class AcademicSessionCreate(AcademicSessionBase):
    pass


class AcademicSessionUpdate(BaseModel):
    name: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    is_active: Optional[bool] = None


class AcademicSessionResponse(AcademicSessionBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Class
class ClassBase(BaseModel):
    name: str
    session_id: int


class ClassCreate(ClassBase):
    subject_ids: Optional[List[int]] = None


class ClassSubjectAssign(BaseModel):
    subject_id: Optional[int] = None
    name: Optional[str] = Field(None, max_length=100)
    code: Optional[str] = Field(None, max_length=50)
    description: Optional[str] = Field(None, max_length=2000)

    @field_validator("code")
    @classmethod
    def normalise_code(cls, v: Optional[str]) -> Optional[str]:
        return v.strip().upper() if v else v


class ClassResponse(ClassBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Section
class SectionBase(BaseModel):
    name: str
    class_id: int


class SectionCreate(SectionBase):
    pass


class SectionResponse(SectionBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Subject
class SubjectBase(BaseModel):
    name: str
    code: str
    description: Optional[str] = None


class SubjectCreate(SubjectBase):
    # Request-only constraints (SubjectBase is also the response model).
    name: str = Field(..., min_length=1, max_length=100)
    code: str = Field(..., min_length=1, max_length=50)
    description: Optional[str] = Field(None, max_length=2000)

    @field_validator("code")
    @classmethod
    def normalise_code(cls, v: str) -> str:
        return v.strip().upper()


class SubjectResponse(SubjectBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Teacher
class TeacherBase(BaseModel):
    employee_id: str
    full_name: str
    department: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None


class TeacherCreate(TeacherBase):
    user_id: Optional[int] = None
    create_user_account: bool = False
    # Optional. When omitted a random one-time password is generated and returned once in the response.
    initial_password: Optional[str] = Field(None, max_length=128)

    @field_validator("initial_password")
    @classmethod
    def validate_initial_password(cls, v: Optional[str]) -> Optional[str]:
        if v:
            validate_password_policy(v)
        return v or None


class TeacherResponse(TeacherBase):
    id: int
    user_id: Optional[int] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TeacherCreateResponse(TeacherResponse):
    # Only present in the response to the creation request, and only when the server generated it.
    initial_password: Optional[str] = None


# Student
class StudentBase(BaseModel):
    admission_number: str
    full_name: str
    class_id: int
    section_id: Optional[int] = None
    gender: Optional[str] = None
    contact_email: Optional[EmailStr] = None
    contact_phone: Optional[str] = None
    is_synthetic: bool = False


class StudentCreate(StudentBase):
    pass


class StudentRosterItem(BaseModel):
    admission_number: str = Field(..., min_length=1, max_length=50)
    full_name: str = Field(..., min_length=1, max_length=150)
    class_id: int
    section_id: Optional[int] = None
    gender: Optional[str] = Field(None, max_length=20)
    contact_email: Optional[str] = Field(None, max_length=255)
    contact_phone: Optional[str] = Field(None, max_length=50)


class StudentRosterImport(BaseModel):
    students: List[StudentRosterItem] = Field(..., max_length=2000)


class ClaimCodeItem(BaseModel):
    admission_number: str
    full_name: str
    class_id: int
    claim_code: str


class RosterImportResponse(BaseModel):
    imported: int
    skipped: int
    errors: List[dict] = []
    # One-time codes for the newly imported students. They are NOT stored in readable form and
    # cannot be shown again; hand them out now (or re-issue them later).
    claim_codes: List[ClaimCodeItem] = []


class ReissueClaimCodesRequest(BaseModel):
    class_id: Optional[int] = None
    admission_numbers: Optional[List[str]] = Field(None, max_length=2000)


class StudentResponse(StudentBase):
    id: int
    user_id: Optional[int] = None
    is_roster_claimed: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Enrollment
class EnrollmentCreate(BaseModel):
    student_id: int
    session_id: int
    class_id: int
    section_id: Optional[int] = None
    roll_number: Optional[str] = None


class EnrollmentResponse(EnrollmentCreate):
    id: int
    status: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ClassSubjectTeacher Assignment
class TeacherAssignmentCreate(BaseModel):
    session_id: int
    class_id: int
    section_id: Optional[int] = None
    subject_id: int
    teacher_id: int


class TeacherAssignmentResponse(TeacherAssignmentCreate):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
