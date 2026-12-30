from fastapi import APIRouter
from backend.app.core.config import settings
from backend.app.api.v1 import (
    analytics,
    announcements,
    assignments,
    attendance,
    audit,
    auth,
    doubts,
    exams,
    institution,
    legal,
    marks,
    ml,
    recommendations,
    reports,
    school_imports,
    student_support,
    students,
    users,
)

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(institution.router)
api_router.include_router(attendance.router)
api_router.include_router(exams.router)
api_router.include_router(marks.router)
api_router.include_router(assignments.router)
api_router.include_router(announcements.router)
api_router.include_router(doubts.router)
api_router.include_router(analytics.router)
if settings.predictions_enabled:
    api_router.include_router(ml.router)
    api_router.include_router(recommendations.router)
api_router.include_router(students.router)
api_router.include_router(reports.router)
api_router.include_router(audit.router)
api_router.include_router(school_imports.router)
api_router.include_router(student_support.router)
api_router.include_router(legal.router)

