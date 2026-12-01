"""
Minimal, idempotent "add missing column" upgrades that run at startup after create_all().

create_all() creates missing TABLES but never adds columns to tables that already exist, which is
exactly the situation on an existing Postgres database after a model change. This module replaces the
old SQLite-only PRAGMA checks. It is a stop-gap: moving to Alembic migrations is the longer-term fix.
"""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from backend.app.core.logging import logger

# (table, column, column definition for the postgres dialect, definition for other dialects)
_COLUMN_UPGRADES = [
    ("submissions", "attachment_url", "VARCHAR(500)", "VARCHAR(500)"),
    ("exams", "time_slot", "VARCHAR(50) DEFAULT '09:00 AM - 12:00 PM'", "VARCHAR(50) DEFAULT '09:00 AM - 12:00 PM'"),
    ("exams", "datesheet_filename", "VARCHAR(255)", "VARCHAR(255)"),
    ("users", "token_version", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "must_change_password", "BOOLEAN NOT NULL DEFAULT FALSE", "BOOLEAN NOT NULL DEFAULT 0"),
    ("students", "claim_code_hash", "VARCHAR(255)", "VARCHAR(255)"),
]


# Indexes that speed up the teacher-scope checks, attendance/marks lookups and exports. CREATE INDEX IF NOT EXISTS
# works on PostgreSQL and SQLite and does nothing when the index is already there.
_INDEXES = [
    ("ix_cst_teacher_session", "class_subject_teacher", "teacher_id, session_id"),
    ("ix_attendance_session_class_date", "attendance_records", "session_id, class_id, date"),
    ("ix_attendance_student_session", "attendance_records", "student_id, session_id"),
    ("ix_marks_student", "marks", "student_id"),
    ("ix_marks_exam", "marks", "exam_id"),
    ("ix_submissions_student", "submissions", "student_id"),
    ("ix_enrollments_class_session", "enrollments", "class_id, session_id"),
    ("ix_exams_session_class", "exams", "session_id, class_id"),
    ("ix_doubts_session_subject", "doubt_questions", "session_id, subject_id"),
    ("ix_students_class_section", "students", "class_id, section_id"),
]


def ensure_indexes(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    for name, table, columns in _INDEXES:
        if table not in tables:
            continue
        try:
            with engine.begin() as conn:
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})"))
        except Exception as exc:
            logger.error(f"Index {name} could not be created: {type(exc).__name__}")


def ensure_schema_upgrades(engine: Engine) -> None:
    dialect = engine.dialect.name
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    for table, column, pg_ddl, other_ddl in _COLUMN_UPGRADES:
        if table not in tables:
            continue
        existing = {c["name"] for c in inspect(engine).get_columns(table)}
        if column in existing:
            continue
        try:
            with engine.begin() as conn:
                if dialect == "postgresql":
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {pg_ddl}"))
                else:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {other_ddl}"))
            logger.info(f"Schema upgrade applied: {table}.{column}")
        except Exception as exc:  # another instance may have added it first, or the DB role lacks ALTER
            logger.error(f"Schema upgrade for {table}.{column} failed: {type(exc).__name__}")
    ensure_indexes(engine)
