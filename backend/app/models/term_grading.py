from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint

from backend.app.core.database import Base
from backend.app.models.base import TimestampMixin


class GradingTerm(Base, TimestampMixin):
    __tablename__ = "grading_terms"

    id = Column(Integer, primary_key=True)
    class_id = Column(Integer, ForeignKey("classes.id", ondelete="RESTRICT"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)

    __table_args__ = (UniqueConstraint("class_id", "name", name="uq_grading_term_name"),)


class GradingPolicy(Base, TimestampMixin):
    __tablename__ = "grading_policies"

    id = Column(Integer, primary_key=True)
    term_id = Column(Integer, ForeignKey("grading_terms.id", ondelete="CASCADE"), nullable=False)
    revision = Column(Integer, nullable=False)
    effective_from = Column(Date, nullable=False)
    rules = Column(JSON, nullable=False)

    __table_args__ = (UniqueConstraint("term_id", "revision", name="uq_grading_policy_revision"),)


class GradeAdjustment(Base, TimestampMixin):
    __tablename__ = "grade_adjustments"

    id = Column(Integer, primary_key=True)
    exam_id = Column(Integer, ForeignKey("exams.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(20), nullable=False)
    score = Column(String(32), nullable=True)

    __table_args__ = (UniqueConstraint("exam_id", "student_id", name="uq_grade_adjustment"),)


class ReportBatch(Base, TimestampMixin):
    __tablename__ = "report_card_batches"

    id = Column(Integer, primary_key=True)
    term_id = Column(Integer, ForeignKey("grading_terms.id", ondelete="RESTRICT"), nullable=False)
    section_key = Column(Integer, nullable=False)  # 0 identifies students without a section
    policy_id = Column(Integer, ForeignKey("grading_policies.id", ondelete="RESTRICT"), nullable=True)
    revision = Column(Integer, nullable=False)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    status = Column(String(20), nullable=False)
    source_digest = Column(String(64), nullable=True)
    notes = Column(JSON, nullable=False, default=dict)
    school_name = Column(String(160), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)

    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (UniqueConstraint("term_id", "section_key", "revision", name="uq_report_card_batch_revision"),)


class TermCard(Base):
    __tablename__ = "term_report_cards"

    id = Column(Integer, primary_key=True)
    batch_id = Column(Integer, ForeignKey("report_card_batches.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    snapshot = Column(JSON, nullable=False)

    __table_args__ = (UniqueConstraint("batch_id", "student_id", name="uq_term_report_card_student"),)


class GuardianLink(Base):
    __tablename__ = "guardian_links"

    id = Column(Integer, primary_key=True)
    guardian_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    relationship = Column(String(30), nullable=False)
    verified_at = Column(DateTime(timezone=True), nullable=False)
    verified_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("guardian_id", "student_id", name="uq_guardian_student"),)
