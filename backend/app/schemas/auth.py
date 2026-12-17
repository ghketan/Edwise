from typing import Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from backend.app.core.security import validate_password_policy
from backend.app.models.user import UserRole
from backend.app.schemas.user import StudentProfileSummary, TeacherProfileSummary


def _check_password(v: str) -> str:
    validate_password_policy(v)  # raises ValueError -> reported as a 422 validation error
    return v


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    role: UserRole
    user_id: int
    username: str
    student_id: Optional[int] = None
    teacher_id: Optional[int] = None
    must_change_password: bool = False
    student_profile: Optional[StudentProfileSummary] = None
    teacher_profile: Optional[TeacherProfileSummary] = None

    model_config = ConfigDict(from_attributes=True)


class TokenPayload(BaseModel):
    sub: str
    role: str
    type: str
    exp: int


class LoginRequest(BaseModel):
    otp: Optional[str] = Field(None, pattern=r"^[0-9]{6}$")
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=128)


class StudentRegisterRequest(BaseModel):
    """
    Contract API-002: Student self-registration by claiming a roster record.
    The claim code is issued by the school together with the roster (see /institution/roster/*).
    """
    admission_number: str = Field(..., min_length=1, max_length=50)
    class_id: int
    claim_code: str = Field(..., min_length=6, max_length=32)
    password: str = Field(..., min_length=8, max_length=128)
    contact_email: Optional[EmailStr] = None
    contact_phone: Optional[str] = Field(None, max_length=50)

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _check_password(v)


class StudentRegisterResponse(BaseModel):
    message: str = "Account activated. You can now sign in with your admission number and password."
    status: str = "activated"


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10, max_length=4096)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        return _check_password(v)
