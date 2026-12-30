from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.app.api.deps import get_db, limit_per_user, require_coordinator, require_support_lead, require_support_staff
from backend.app.api.v1.reports import export_slot
from backend.app.core.rate_limit import EXPORTS_PER_USER
from backend.app.models.user import User
from backend.app.schemas.student_support import (
    Assignee, CaseEvent, CaseResult, CaseUpdate, ReviewDecision, ReviewQuery, ReviewQueue, SupportContext,
)
from backend.app.services.coordinator_service import coordination_options
from backend.app.services.audit_service import create_audit_entry
from backend.app.services import student_support_service as support
from backend.app.services.weekly_review_exports import weekly_excel, weekly_pdf
from backend.app.services.weekly_review_service import WeeklyQuery, WeeklyReview, weekly_review

router = APIRouter(prefix="/student-support", tags=["Student support"])


@router.get("/coordination-options")
def options(session_id: Annotated[int, Query(gt=0)], db: Session = Depends(get_db),
            user: User = Depends(require_coordinator)):
    return coordination_options(db, user, session_id)


@router.get("/weekly-review", response_model=WeeklyReview)
def weekly(query: Annotated[WeeklyQuery, Query()], db: Session = Depends(get_db),
           user: User = Depends(require_support_lead)):
    return weekly_review(db, user, query)


@router.get("/weekly-review/{file_format}", dependencies=[Depends(limit_per_user(EXPORTS_PER_USER))])
def weekly_export(file_format: Literal["pdf", "excel"], query: Annotated[WeeklyQuery, Query()],
                  db: Session = Depends(get_db), user: User = Depends(require_support_lead)):
    with export_slot():
        report = weekly_review(db, user, query)
        if file_format == "pdf":
            content, extension, media_type = weekly_pdf(report), "pdf", "application/pdf"
        else:
            content, extension, media_type = weekly_excel(report), "xlsx", (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
    create_audit_entry(db, user.id, f"weekly_review.exported_{file_format}", "weekly_review", query.class_id,
                       new_values={**query.model_dump(mode="json"), "week_end": report.current.end.isoformat()})
    db.commit()
    filename = f"edwise-weekly-review-{report.current.end.isoformat()}.{extension}"
    return StreamingResponse(content, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store",
    })


@router.get("/review", response_model=ReviewQueue)
def review(query: Annotated[ReviewQuery, Query()], db: Session = Depends(get_db),
           user: User = Depends(require_support_staff)):
    return support.read_review_queue(db, user, query)


@router.get("/assignees", response_model=list[Assignee])
def assignees(query: Annotated[SupportContext, Query()], db: Session = Depends(get_db),
              user: User = Depends(require_support_lead)):
    return support.list_assignees(db, user, query)


@router.post("/decisions", status_code=201)
def decisions(payload: ReviewDecision, db: Session = Depends(get_db), user: User = Depends(require_support_staff)):
    return {"id": support.decide(db, user, payload)}


@router.get("/follow-ups", response_model=list[CaseResult])
def follow_ups(query: Annotated[SupportContext, Query()], db: Session = Depends(get_db),
               user: User = Depends(require_support_staff)):
    return support.list_cases(db, user, query)


@router.get("/follow-ups/{case_id}/history", response_model=list[CaseEvent])
def history(case_id: int, db: Session = Depends(get_db), user: User = Depends(require_support_staff)):
    return support.case_history(db, user, case_id)


@router.patch("/follow-ups/{case_id}")
def update(case_id: int, payload: CaseUpdate, db: Session = Depends(get_db),
           user: User = Depends(require_support_staff)):
    return {"id": support.update_case(db, user, case_id, payload)}
