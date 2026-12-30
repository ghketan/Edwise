from sqlalchemy import Column, Date, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from backend.app.core.database import Base
from backend.app.models.base import TimestampMixin


class SchoolImportProfile(Base, TimestampMixin):
    __tablename__ = "school_import_profiles"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    kind = Column(String(20), nullable=False)
    column_map = Column(JSON, nullable=False)
    date_format = Column(String(20), nullable=False)


class SchoolImportRun(Base, TimestampMixin):
    __tablename__ = "school_import_runs"

    id = Column(Integer, primary_key=True)
    confirmation = Column(String(64), unique=True, nullable=False)
    source_name = Column(String(100), nullable=False)
    source_digest = Column(String(64), nullable=False)
    session_id = Column(Integer, ForeignKey("academic_sessions.id", ondelete="CASCADE"), nullable=False)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind = Column(String(20), nullable=False)
    target = Column(JSON, nullable=False)
    counts = Column(JSON, nullable=False)

    __table_args__ = (Index("ix_school_import_runs_class", "class_id", "id"),)


class SupportCase(Base, TimestampMixin):
    __tablename__ = "support_cases"

    id = Column(Integer, primary_key=True)
    context_key = Column(String(100), unique=True, nullable=False)
    session_id = Column(Integer, ForeignKey("academic_sessions.id", ondelete="CASCADE"), nullable=False)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False)
    subject_id = Column(Integer, ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False)
    section_id = Column(Integer, ForeignKey("sections.id", ondelete="CASCADE"), nullable=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    teacher_id = Column(Integer, ForeignKey("teachers.id", ondelete="SET NULL"), nullable=True)
    signal_key = Column(String(64), nullable=False)
    evidence = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False)
    action = Column(Text, nullable=True)
    due_date = Column(Date, nullable=True)
    recheck_date = Column(Date, nullable=True)
    outcome = Column(String(30), nullable=True)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version}

    __table_args__ = (Index("ix_support_cases_context", "class_id", "subject_id", "section_id"),)


class CoordinatorAssignment(Base):
    __tablename__ = "coordinator_assignments"

    id = Column(Integer, primary_key=True)
    coordinator_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="CASCADE"), nullable=False)
    section_id = Column(Integer, ForeignKey("sections.id", ondelete="CASCADE"), nullable=True)

    __table_args__ = (
        UniqueConstraint("coordinator_id", "class_id", "section_id", name="uq_coordinator_section"),
        Index("uq_coordinator_whole_class", coordinator_id, class_id, unique=True,
              postgresql_where=section_id.is_(None), sqlite_where=section_id.is_(None)),
    )
