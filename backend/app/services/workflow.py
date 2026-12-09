"""Contract workflow use-cases. Routers call these; these call the state machine.

Each function mutates the session, records an audit entry and commits.
"""
import re
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..adapters import ESignProvider, Notifier, Storage
from ..config import Settings
from ..errors import Conflict, Forbidden, PayloadTooLarge, Unprocessable, UnsupportedMediaType
from ..models import (
    ApprovalStep,
    AuditLog,
    Contract,
    ContractStatus,
    ContractVersion,
    Counterparty,
    Role,
    StepStatus,
    User,
)
from ..state_machine import Event, InvalidTransition, add_months, next_status, required_approval_roles

ALLOWED_UPLOADS = {
    ".pdf": {"application/pdf"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
    ".doc": {"application/msword"},
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def audit(db: Session, contract_id: int, action: str, user: User | None, **details) -> None:
    db.add(AuditLog(entity="contract", entity_id=contract_id, action=action,
                    user_id=user.id if user else None, details=details or None))


def _transition(contract: Contract, event: Event) -> None:
    try:
        contract.status = next_status(contract.status, event)
    except InvalidTransition as exc:
        raise Conflict(str(exc)) from None


def _require(user: User, contract: Contract, *, owner: bool = False, roles: set[Role] = frozenset()) -> None:
    allowed = user.role == Role.ADMIN or user.role in roles or (owner and contract.owner_id == user.id)
    if not allowed:
        raise Forbidden("You are not allowed to perform this action on this contract")


def _check_counterparty(db: Session, counterparty_id: int | None) -> None:
    if counterparty_id is not None and db.get(Counterparty, counterparty_id) is None:
        raise Unprocessable("Unknown counterparty_id")


# --- Create / update -----------------------------------------------------------
def create_contract(db: Session, user: User, data: dict) -> Contract:
    _check_counterparty(db, data.get("counterparty_id"))
    contract = Contract(**data, owner_id=user.id, status=ContractStatus.DRAFT)
    db.add(contract)
    db.flush()
    audit(db, contract.id, "created", user, title=contract.title)
    db.commit()
    db.refresh(contract)
    return contract


def update_contract(db: Session, user: User, contract: Contract, changes: dict) -> Contract:
    _require(user, contract, owner=True)
    if contract.status != ContractStatus.DRAFT:
        raise Conflict("Only draft contracts can be edited")
    if "counterparty_id" in changes:
        _check_counterparty(db, changes["counterparty_id"])
    start = changes.get("start_date", contract.start_date)
    end = changes.get("end_date", contract.end_date)
    if start and end and end < start:
        raise Unprocessable("end_date must be on or after start_date")
    for field, value in changes.items():
        setattr(contract, field, value)
    audit(db, contract.id, "updated", user, fields=sorted(changes))
    db.commit()
    db.refresh(contract)
    return contract


# --- Documents -------------------------------------------------------------------
def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "document"


def add_version(db: Session, storage: Storage, settings: Settings, user: User, contract: Contract,
                filename: str, content_type: str, data: bytes, embedder=None, extracted=None) -> ContractVersion:
    _require(user, contract, owner=True, roles={Role.LEGAL})
    if contract.status != ContractStatus.DRAFT:
        raise Conflict("Documents can only be uploaded while the contract is a draft")
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_UPLOADS:
        raise UnsupportedMediaType(f"Unsupported file type '{ext or filename}'. Allowed: {', '.join(ALLOWED_UPLOADS)}")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise PayloadTooLarge(f"File exceeds {settings.max_upload_mb} MB limit")

    version_no = (contract.versions[-1].version_no + 1) if contract.versions else 1
    key = f"contracts/{contract.id}/v{version_no}/{uuid.uuid4().hex}-{_safe_filename(filename)}"
    storage.save(key, data, content_type)
    version = ContractVersion(contract_id=contract.id, version_no=version_no, filename=filename,
                              content_type=content_type, storage_key=key, size_bytes=len(data),
                              uploaded_by_id=user.id)
    db.add(version)
    db.flush()
    chunks = 0
    if embedder is not None:  # feed the knowledge layer used by the AI assistant
        from ..documents import extract_text
        from ..knowledge import index_document

        extracted = extracted or extract_text(filename, content_type, data)
        chunks = index_document(db, embedder, contract.id, version.id, extracted.text)
    audit(db, contract.id, "version_uploaded", user, version_no=version_no, filename=filename, indexed_chunks=chunks)
    db.commit()
    db.refresh(version)
    return version


# --- Approvals -------------------------------------------------------------------
def submit_for_approval(db: Session, settings: Settings, user: User, contract: Contract) -> Contract:
    _require(user, contract, owner=True)
    if not contract.versions:
        raise Conflict("Upload a contract document before submitting for approval")
    _transition(contract, Event.SUBMIT)
    contract.approval_round += 1
    roles = required_approval_roles(contract.contract_type, contract.value,
                                    settings.finance_approval_threshold, settings.executive_approval_threshold)
    for order, role in enumerate(roles, start=1):
        db.add(ApprovalStep(contract_id=contract.id, round=contract.approval_round, step_order=order, role=role))
    audit(db, contract.id, "submitted", user, round=contract.approval_round, chain=[r.value for r in roles])
    db.commit()
    db.refresh(contract)
    return contract


def _round_steps(contract: Contract) -> list[ApprovalStep]:
    return [s for s in contract.approval_steps if s.round == contract.approval_round]


def is_current_step(step: ApprovalStep) -> bool:
    contract = step.contract
    if contract.status != ContractStatus.PENDING_APPROVAL or step.round != contract.approval_round:
        return False
    if step.status != StepStatus.PENDING:
        return False
    earlier = [s for s in _round_steps(contract) if s.step_order < step.step_order]
    return all(s.status == StepStatus.APPROVED for s in earlier)


def decide(db: Session, user: User, step: ApprovalStep, approve: bool, comments: str | None) -> ApprovalStep:
    if step.status != StepStatus.PENDING:
        raise Conflict(f"This step is already {step.status.value}")
    if user.role != step.role and user.role != Role.ADMIN:
        raise Forbidden(f"This step must be decided by the {step.role.value} role")
    if not is_current_step(step):
        raise Conflict("Earlier approval steps are still pending")

    contract = step.contract
    step.approver_id, step.comments, step.decided_at = user.id, comments, _now()
    if approve:
        step.status = StepStatus.APPROVED
        audit(db, contract.id, "step_approved", user, role=step.role.value, comments=comments)
        if all(s.status == StepStatus.APPROVED for s in _round_steps(contract)):
            _transition(contract, Event.APPROVE)
            audit(db, contract.id, "approved", user)
    else:
        step.status = StepStatus.REJECTED
        for other in _round_steps(contract):
            if other.status == StepStatus.PENDING:
                other.status = StepStatus.CANCELLED
        _transition(contract, Event.REJECT)
        audit(db, contract.id, "rejected", user, role=step.role.value, comments=comments)
    db.commit()
    db.refresh(step)
    return step


def pending_steps_for(db: Session, user: User) -> list[ApprovalStep]:
    query = select(ApprovalStep).where(ApprovalStep.status == StepStatus.PENDING).order_by(ApprovalStep.id)
    if user.role != Role.ADMIN:
        query = query.where(ApprovalStep.role == user.role)
    return [s for s in db.scalars(query) if is_current_step(s)]


# --- Signature ----------------------------------------------------------------------
def send_for_signature(db: Session, storage: Storage, esign: ESignProvider, user: User,
                       contract: Contract) -> Contract:
    _require(user, contract, owner=True, roles={Role.LEGAL})
    _transition(contract, Event.SEND_FOR_SIGNATURE)
    latest = contract.versions[-1]
    signers = [contract.owner.email]
    if contract.counterparty and contract.counterparty.contact_email:
        signers.append(contract.counterparty.contact_email)
    contract.esign_envelope_id = esign.send(contract_id=contract.id, title=contract.title,
                                            document=storage.read(latest.storage_key),
                                            filename=latest.filename, signer_emails=signers)
    audit(db, contract.id, "sent_for_signature", user, envelope_id=contract.esign_envelope_id,
          version_no=latest.version_no)
    db.commit()
    db.refresh(contract)
    return contract


def handle_esign_event(db: Session, contract: Contract, event: str) -> Contract:
    if event == "completed":
        _transition(contract, Event.SIGNED)
        contract.signed_at = _now()
        audit(db, contract.id, "signed", None, envelope_id=contract.esign_envelope_id)
    else:
        _transition(contract, Event.SIGNATURE_DECLINED)
        audit(db, contract.id, "signature_declined", None, envelope_id=contract.esign_envelope_id)
        contract.esign_envelope_id = None
    db.commit()
    return contract


def terminate(db: Session, user: User, contract: Contract, reason: str | None = None) -> Contract:
    _require(user, contract, roles={Role.LEGAL})
    _transition(contract, Event.TERMINATE)
    audit(db, contract.id, "terminated", user, reason=reason)
    db.commit()
    db.refresh(contract)
    return contract


# --- Scheduled job ------------------------------------------------------------------
def run_daily_job(db: Session, notifier: Notifier, today: date | None = None) -> dict[str, list[int]]:
    """Expire lapsed contracts, auto-renew rolling ones, and send renewal reminders.

    Triggered by Cloud Scheduler -> POST /api/jobs/daily. Idempotent: safe to re-run.
    """
    today = today or date.today()
    expired, renewed, reminders = [], [], []
    active = db.scalars(select(Contract).where(Contract.status == ContractStatus.ACTIVE,
                                               Contract.end_date.is_not(None)).order_by(Contract.id)).all()
    for c in active:
        if c.end_date < today:
            if c.auto_renew:
                old_end = c.end_date
                while c.end_date < today:
                    c.end_date = add_months(c.end_date, c.renewal_term_months)
                audit(db, c.id, "auto_renewed", None, from_end_date=str(old_end), to_end_date=str(c.end_date))
                renewed.append(c.id)
            else:
                _transition(c, Event.EXPIRE)
                audit(db, c.id, "expired", None)
                expired.append(c.id)
                continue
        days_left = (c.end_date - today).days
        if 0 <= days_left <= c.notice_period_days:
            reminders.append(c.id)
            action = "will auto-renew" if c.auto_renew else "will expire"
            notifier.notify([c.owner.email], f"Contract '{c.title}' {action} on {c.end_date}",
                            f"{days_left} days left (notice period {c.notice_period_days} days). "
                            "Decide whether to renew, renegotiate or terminate.")
    db.commit()
    return {"expired": expired, "renewed": renewed, "reminders": reminders}
