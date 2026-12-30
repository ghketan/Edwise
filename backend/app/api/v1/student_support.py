from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.api.deps import get_db, require_admin, require_teacher_or_admin
from backend.app.models.user import User
from backend.app.schemas.student_support import (
    Assignee, CaseEvent, CaseResult, CaseUpdate, ReviewDecision, ReviewQuery, ReviewQueue, SupportContext,
)
from backend.app.services.academic_context import academic_context
from backend.app.services import student_support_service as support

router = APIRouter(prefix="/student-support", tags=["Student support"])


@router.get("/review", response_model=ReviewQueue)
def review(query: Annotated[ReviewQuery, Query()], db: Session = Depends(get_db),
           user: User = Depends(require_teacher_or_admin)):
    return support.read_review_queue(db, user, query)


@router.get("/assignees", response_model=list[Assignee])
def assignees(query: Annotated[SupportContext, Query()], db: Session = Depends(get_db), _: User = Depends(require_admin)):
    academic_context(db, query.session_id, query.class_id, query.section_id, query.subject_id)
    return support.eligible_teachers(db, query)


@router.post("/decisions", status_code=201)
def decisions(payload: ReviewDecision, db: Session = Depends(get_db), user: User = Depends(require_teacher_or_admin)):
    return {"id": support.decide(db, user, payload)}


@router.get("/follow-ups", response_model=list[CaseResult])
def follow_ups(query: Annotated[SupportContext, Query()], db: Session = Depends(get_db),
               user: User = Depends(require_teacher_or_admin)):
    return support.list_cases(db, user, query)


@router.get("/follow-ups/{case_id}/history", response_model=list[CaseEvent])
def history(case_id: int, db: Session = Depends(get_db), user: User = Depends(require_teacher_or_admin)):
    return support.case_history(db, user, case_id)


@router.patch("/follow-ups/{case_id}")
def update(case_id: int, payload: CaseUpdate, db: Session = Depends(get_db),
           user: User = Depends(require_teacher_or_admin)):
    return {"id": support.update_case(db, user, case_id, payload)}
