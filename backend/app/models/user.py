import enum
from sqlalchemy import Boolean, Column, Enum, Integer, String, false
from sqlalchemy.orm import relationship
from backend.app.core.database import Base
from backend.app.models.base import TimestampMixin


class UserRole(str, enum.Enum):
    ADMINISTRATOR = "ADMINISTRATOR"
    TEACHER = "TEACHER"
    STUDENT = "STUDENT"


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, index=True, nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=True)
    hashed_password = Column(String(255), nullable=False)
    role = Column(Enum(UserRole), nullable=False, default=UserRole.STUDENT)
    is_active = Column(Boolean, default=True, nullable=False)
    is_verified = Column(Boolean, default=False, nullable=False)
    # Bumped on logout / password change / admin reset: every token carries the version it was
    # issued under, so bumping it revokes all outstanding access and refresh tokens at once.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    # Set for accounts whose password was chosen by someone else (admin-created, admin-reset).
    must_change_password = Column(Boolean, nullable=False, default=False, server_default=false())

    # Relationships
    student_profile = relationship("Student", back_populates="user", uselist=False)
    teacher_profile = relationship("Teacher", back_populates="user", uselist=False)
    audit_logs = relationship("AuditLog", back_populates="user")

