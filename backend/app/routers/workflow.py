"""Approvals queue, e-sign webhook, dashboard and scheduled-job endpoints."""
import hmac
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db
from ..models import ApprovalStep, Contract, ContractStatus, User
from ..schemas import ContractListItem, DecisionIn, ESignEvent, JobResult, PendingStepOut, StepOut, Summary
from ..security import verify_hmac_signature
from ..services import workflow
from .contracts import visible_contracts_query

router = APIRouter(prefix="/api")


# --- Approvals ------------------------------------------------------------------
@router.get("/approvals/pending", response_model=list[PendingStepOut], tags=["approvals"])
def my_pending_approvals(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return workflow.pending_steps_for(db, user)


@router.post("/approvals/{step_id}/decision", response_model=StepOut, tags=["approvals"])
def decide(step_id: int, body: DecisionIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    step = db.get(ApprovalStep, step_id)
    if not step:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval step not found")
    return workflow.decide(db, user, step, approve=body.decision == "approve", comments=body.comments)


# --- E-signature webhook -----------------------------------------------------------
@router.post("/webhooks/esign", tags=["webhooks"])
async def esign_webhook(request: Request, x_esign_signature: str | None = Header(default=None),
                        db: Session = Depends(get_db)):
    body = await request.body()
    if not verify_hmac_signature(request.app.state.settings.esign_webhook_secret, body, x_esign_signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid webhook signature")
    try:
        event = ESignEvent.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()) from None
    contract = db.scalar(select(Contract).where(Contract.esign_envelope_id == event.envelope_id))
    if not contract:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown envelope")
    workflow.handle_esign_event(db, contract, event.event)
    return {"ok": True, "contract_id": contract.id, "status": contract.status.value}


# --- Dashboard ------------------------------------------------------------------------
@router.get("/dashboard/expiring", response_model=list[ContractListItem], tags=["dashboard"])
def expiring(days: int = Query(default=90, ge=1, le=3650), db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    today = date.today()
    query = visible_contracts_query(user).where(
        Contract.status == ContractStatus.ACTIVE,
        Contract.end_date >= today,
        Contract.end_date <= today + timedelta(days=days),
    ).order_by(Contract.end_date)
    return db.scalars(query).all()


@router.get("/dashboard/summary", response_model=Summary, tags=["dashboard"])
def summary(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    visible = visible_contracts_query(user).subquery()
    rows = db.execute(select(visible.c.status, func.count()).group_by(visible.c.status)).all()
    by_status = {s.value: 0 for s in ContractStatus}
    for status_value, count in rows:
        by_status[status_value.value if hasattr(status_value, "value") else status_value] = count
    return Summary(
        total=sum(by_status.values()),
        by_status=by_status,
        expiring_90_days=len(expiring(90, db, user)),
        my_pending_approvals=len(workflow.pending_steps_for(db, user)),
    )


# --- Scheduled jobs (Cloud Scheduler / Vercel Cron) ------------------------------------
def _check_job_token(request: Request, x_job_token: str | None, authorization: str | None) -> None:
    expected = request.app.state.settings.job_token
    supplied = x_job_token
    if not supplied and authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:]  # Vercel Cron sends "Authorization: Bearer $CRON_SECRET"
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid job token")


@router.post("/jobs/daily", response_model=JobResult, tags=["jobs"])
@router.get("/jobs/daily", response_model=JobResult, tags=["jobs"], include_in_schema=False)
def daily_job(request: Request, x_job_token: str | None = Header(default=None),
              authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    _check_job_token(request, x_job_token, authorization)
    return workflow.run_daily_job(db, request.app.state.notifier)
