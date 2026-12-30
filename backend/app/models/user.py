import enum
from sqlalchemy import Boolean, Column, DateTime, Enum, ForeignKey, Integer, String, false
from sqlalchemy.orm import relationship
from backend.app.core.database import Base
from backend.app.models.base import TimestampMixin


class UserRole(str, enum.Enum):
    ADMINISTRATOR = "ADMINISTRATOR"
    TEACHER = "TEACHER"
    STUDENT = "STUDENT"
    COORDINATOR = "COORDINATOR"
    GUARDIAN = "GUARDIAN"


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

    # Only encrypted TOTP material is persisted. Recovery requires re-enrolment.
    mfa_secret = Column(String(255), nullable=True)
    mfa_counter = Column(Integer, nullable=True)

    # Relationships
    student_profile = relationship("Student", back_populates="user", uselist=False)
    teacher_profile = relationship("Teacher", back_populates="user", uselist=False)
    audit_logs = relationship("AuditLog", back_populates="user")
    refresh_sessions = relationship("RefreshSession", back_populates="user", cascade="all, delete-orphan")


class RefreshSession(Base, TimestampMixin):
    """
    Per-login refresh token family for one-time refresh rotation and reuse detection.
    Each login creates one RefreshSession identified by `session_id` (JWT `sid` claim).
    Refreshing atomically rotates `current_jti_hash`; presenting a previously consumed `jti`
    revokes the entire session family immediately.
    """
    __tablename__ = "refresh_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(64), unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    current_jti_hash = Column(String(64), nullable=False)
    auth_time = Column(Integer, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    version = Column(Integer, nullable=False, default=0, server_default="0")

    user = relationship("User", back_populates="refresh_sessions")
