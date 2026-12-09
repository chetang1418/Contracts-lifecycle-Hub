from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db, get_settings, get_visible_contract, PRIVILEGED_ROLES
from ..errors import Forbidden
from ..models import AuditLog, Contract, ContractStatus, ContractType, Counterparty, Obligation, Role, User
from ..schemas import (
    AuditOut,
    ContractCreate,
    ContractListItem,
    ContractOut,
    ContractUpdate,
    CounterpartyCreate,
    CounterpartyOut,
    ObligationCreate,
    ObligationOut,
    ObligationUpdate,
    VersionOut,
)
from ..services import workflow

router = APIRouter(prefix="/api", tags=["contracts"])


# --- Counterparties ------------------------------------------------------------
@router.post("/counterparties", response_model=CounterpartyOut, status_code=201)
def create_counterparty(body: CounterpartyCreate, db: Session = Depends(get_db),
                        _: User = Depends(get_current_user)):
    cp = Counterparty(**body.model_dump())
    db.add(cp)
    db.commit()
    db.refresh(cp)
    return cp


@router.get("/counterparties", response_model=list[CounterpartyOut])
def list_counterparties(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return db.scalars(select(Counterparty).order_by(Counterparty.name)).all()


# --- Contracts -----------------------------------------------------------------
def visible_contracts_query(user: User):
    query = select(Contract)
    if user.role not in PRIVILEGED_ROLES:
        query = query.where(Contract.owner_id == user.id)
    return query


@router.post("/contracts", response_model=ContractOut, status_code=201)
def create_contract(body: ContractCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return workflow.create_contract(db, user, body.model_dump())


@router.get("/contracts", response_model=list[ContractListItem])
def list_contracts(status_: ContractStatus | None = Query(default=None, alias="status"),
                   contract_type: ContractType | None = None, q: str | None = None,
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = visible_contracts_query(user)
    if status_:
        query = query.where(Contract.status == status_)
    if contract_type:
        query = query.where(Contract.contract_type == contract_type)
    if q:
        query = query.where(func.lower(Contract.title).contains(q.lower()))
    return db.scalars(query.order_by(Contract.id)).all()


@router.get("/contracts/{contract_id}", response_model=ContractOut)
def get_contract(contract: Contract = Depends(get_visible_contract)):
    return contract


@router.patch("/contracts/{contract_id}", response_model=ContractOut)
def update_contract(body: ContractUpdate, contract: Contract = Depends(get_visible_contract),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return workflow.update_contract(db, user, contract, body.model_dump(exclude_unset=True))


# --- Versions ------------------------------------------------------------------
@router.post("/contracts/{contract_id}/versions", response_model=VersionOut, status_code=201)
async def upload_version(request: Request, file: UploadFile = File(...),
                         contract: Contract = Depends(get_visible_contract),
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    data = await file.read()
    return workflow.add_version(db, request.app.state.storage, request.app.state.settings, user, contract,
                                file.filename or "document", file.content_type or "application/octet-stream", data,
                                embedder=request.app.state.embedder)


@router.get("/contracts/{contract_id}/versions", response_model=list[VersionOut])
def list_versions(contract: Contract = Depends(get_visible_contract)):
    return contract.versions


@router.get("/contracts/{contract_id}/versions/{version_id}/download")
def download_version(version_id: int, request: Request, contract: Contract = Depends(get_visible_contract)):
    version = next((v for v in contract.versions if v.id == version_id), None)
    if not version:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    data = request.app.state.storage.read(version.storage_key)
    return Response(content=data, media_type=version.content_type,
                    headers={"Content-Disposition": f'attachment; filename="{version.filename}"'})


# --- Lifecycle actions -----------------------------------------------------------
@router.post("/contracts/{contract_id}/submit", response_model=ContractOut)
def submit(request: Request, contract: Contract = Depends(get_visible_contract),
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return workflow.submit_for_approval(db, request.app.state.settings, user, contract)


@router.post("/contracts/{contract_id}/sign", response_model=ContractOut)
def send_for_signature(request: Request, contract: Contract = Depends(get_visible_contract),
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return workflow.send_for_signature(db, request.app.state.storage, request.app.state.esign, user, contract)


@router.post("/contracts/{contract_id}/terminate", response_model=ContractOut)
def terminate(contract: Contract = Depends(get_visible_contract), db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    return workflow.terminate(db, user, contract)


# --- Obligations -------------------------------------------------------------------
@router.post("/contracts/{contract_id}/obligations", response_model=ObligationOut, status_code=201)
def create_obligation(body: ObligationCreate, contract: Contract = Depends(get_visible_contract),
                      db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ob = Obligation(contract_id=contract.id, **body.model_dump())
    db.add(ob)
    workflow.audit(db, contract.id, "obligation_added", user, description=body.description)
    db.commit()
    db.refresh(ob)
    return ob


@router.get("/contracts/{contract_id}/obligations", response_model=list[ObligationOut])
def list_obligations(contract: Contract = Depends(get_visible_contract)):
    return contract.obligations


@router.patch("/obligations/{obligation_id}", response_model=ObligationOut)
def update_obligation(obligation_id: int, body: ObligationUpdate, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    ob = db.get(Obligation, obligation_id)
    is_owner, is_responsible = ob is not None and ob.contract.owner_id == user.id, ob is not None and ob.responsible_id == user.id
    if not ob or not (user.role in PRIVILEGED_ROLES or is_owner or is_responsible):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Obligation not found")
    if not (user.role in {Role.LEGAL, Role.ADMIN} or is_owner or is_responsible):
        raise Forbidden("Only the contract owner, legal or the responsible person can update obligations")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(ob, field, value)
    workflow.audit(db, ob.contract_id, "obligation_updated", user, obligation_id=ob.id)
    db.commit()
    db.refresh(ob)
    return ob


# --- Audit -------------------------------------------------------------------------
@router.get("/contracts/{contract_id}/audit", response_model=list[AuditOut])
def audit_trail(contract: Contract = Depends(get_visible_contract), db: Session = Depends(get_db)):
    return db.scalars(select(AuditLog).where(AuditLog.entity == "contract", AuditLog.entity_id == contract.id)
                      .order_by(AuditLog.id)).all()
