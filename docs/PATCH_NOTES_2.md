# EDWISE patch 2: teacher authorization + honesty fixes

Apply **after** patch 1 (`edwise-security-batch.patch`): `git apply --whitespace=nowarn edwise-security-batch-2.patch`
(or unzip `edwise_security_patch_2.zip` over the repo root). Then `python -m pytest tests -q` and `npm run build`.

## The policy that was implemented (my default: you did not choose one)
All teacher visibility rules live in **one file: `backend/app/core/scope.py`** (pure Python, unit-tested). A teacher's authority
comes from their `ClassSubjectTeacher` rows for the session (a row without a section covers every section).

| Kind of data | Teacher sees |
|---|---|
| Subject-level: marks, attendance, doubts, per-subject analytics, assignments | only subjects they teach, only in the sections they teach |
| Whole-student: estimate, recommendations, badges, attendance goal | students in a class **and section** they teach (any subject) |
| Class-wide: class Excel export, declining list, lesson plan, attendance analytics | their sections' students, and figures for their own subjects |
| Student contact details (email, phone, login link) | never (administrators only) |

To make it stricter (e.g. whole-student views for a class teacher only) change the methods in `scope.py` / the check in
`deps.check_student_scope`; to loosen it, the same. Session handling: when no session is given the **active** session is used,
so an assignment from a past session no longer grants access (before: any assignment ever).

## What changed
- **Doubts:** teachers see/answer only doubts for subjects they teach to that student's section; cannot overwrite a colleague's
  answer; answers are audited; students can only ask about subjects of their own class.
- **Student list / detail:** section-aware, session-aware, and without contact details for teachers.
- **Analytics:** `attendance` needs a class or student for teachers and is limited to their subjects/sections;
  `student-vs-class`, `declining-performance`, `ai-lesson-plan` and report exports are filtered the same way.
- **Class export:** class-wide numbers are computed once instead of once per student (the old code was roughly quadratic),
  reports run in the thread pool with a 20 s wait for one of two slots (503 instead of hanging).
- **Honest data:** the lesson plan no longer invents "Mathematics 68%" when there are no marks (it returns an error);
  the simulator no longer returns made-up 74/77/79 when a model file is missing (503); badges contain no rank or cohort size
  (`top_performer` replaced by a non-comparative `high_achiever`); students no longer receive `risk_level` from the simulator;
  student cards say "On Track / Needs Attention" instead of "Low / High Risk of Failure".
- **Recommendations:** "missing assignments" counts only work whose deadline has passed.
- **Predictions:** at most one stored row per student/session/model/day (reads no longer grow the table).
- **Announcements:** school-wide notices are admin-only; section-targeted notices reach only that section; teachers see
  school-wide notices plus their own classes'.
- **ML:** cluster descriptions are attached by ranking the cluster centres, not by arbitrary K-Means ids (takes effect when
  the models are next trained). Simulator slot wait has a 10 s timeout.
- **Database:** indexes for the scope/export queries are created at startup (`CREATE INDEX IF NOT EXISTS`).
- **Legal/privacy text** rewritten so every statement matches the code (no OTP, no "cryptographic" ledger, no inactivity timeout,
  no FERPA/CBSE/DPDP compliance claim, no AES-256/TLS-1.3 claim; third-party services and Google Fonts disclosed).

## Manual change (file not available when this patch was prepared)
`backend/app/api/v1/marks.py`, in `api_get_student_marks`: replace
`allowed_subjects = get_teacher_subject_ids(db, current_user, session_id=session_id)` with
`allowed_subjects = teacher_student_subject_ids(db, current_user, student_id, session_id)`
and import `teacher_student_subject_ids` from `backend.app.api.deps` (drop the now-unused `get_teacher_subject_ids` import).
Without it a teacher of Math in Grade 9 and Science in Grade 10 could still see a Grade 10 student's Math marks.

## Behaviour changes people will notice
- Teachers see fewer students/doubts/rows than before (by design). Check the demo teachers' assignments in the seed.
- Teacher class exports and student reports say "Limited view" and contain only their subjects.
- Lesson plan on a class without marks shows an error message instead of a fake plan; the simulator can show "busy/unavailable".
- Students no longer see class rank or "risk" wording. The README must be aligned too (see below).

## Still open
1. README: remove/adjust "<1 MB / <100 ms for 500 students" claims and anything about OTP; it now matches the code for rankings,
   risk labels, claim codes and audit trail.
2. Uploaded files are lost on redeploy (container disk); `react-router-dom` advisory; Alembic migrations.
3. ML metadata labels (tree count, "XGBoost" = HistGradientBoosting, "grouped CV" = plain KFold) and the synthetic-data caveat on metrics.
4. `get_class_subjects` still falls back to all subjects when a class has none configured.
5. Exam-level analytics are class aggregates (not section-filtered).

## Testing status
Run here: compile + undefined-name scan of every changed file; unit tests for the scope rules and rate limiter (9 tests passed).
**Not run here:** the FastAPI app and SQLAlchemy queries (not installable offline). `tests/test_authorization_scope.py` builds a small
school and checks doubts, student lists, PII, past-session access, analytics filtering, announcements and exports end to end - run it first.
