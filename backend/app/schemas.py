from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from .models import ContractStatus, ContractType, ObligationStatus, Role, StepStatus


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Auth / users -----------------------------------------------------------
class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(ORM):
    id: int
    email: str
    full_name: str
    role: Role


class UserCreate(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=255)
    full_name: str = Field(min_length=1, max_length=255)
    role: Role
    password: str = Field(min_length=8)


# --- Counterparties ---------------------------------------------------------
class CounterpartyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    registration_no: str | None = None
    address: str | None = None
    contact_email: str | None = None


class CounterpartyOut(ORM, CounterpartyCreate):
    id: int


# --- Contracts --------------------------------------------------------------
class _DateRangeMixin(BaseModel):
    @model_validator(mode="after")
    def _check_dates(self):
        start, end = getattr(self, "start_date", None), getattr(self, "end_date", None)
        if start and end and end < start:
            raise ValueError("end_date must be on or after start_date")
        return self


class ContractCreate(_DateRangeMixin):
    title: str = Field(min_length=1, max_length=255)
    contract_type: ContractType
    counterparty_id: int | None = None
    value: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str = Field(default="GBP", min_length=3, max_length=3)
    start_date: date | None = None
    end_date: date | None = None
    auto_renew: bool = False
    renewal_term_months: int = Field(default=12, ge=1, le=120)
    notice_period_days: int = Field(default=30, ge=0, le=730)
    payment_terms: str | None = Field(default=None, max_length=255)


class ContractUpdate(_DateRangeMixin):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    contract_type: ContractType | None = None
    counterparty_id: int | None = None
    value: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    start_date: date | None = None
    end_date: date | None = None
    auto_renew: bool | None = None
    renewal_term_months: int | None = Field(default=None, ge=1, le=120)
    notice_period_days: int | None = Field(default=None, ge=0, le=730)
    payment_terms: str | None = Field(default=None, max_length=255)


class VersionOut(ORM):
    id: int
    version_no: int
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime
    uploaded_by: UserOut


class StepOut(ORM):
    id: int
    round: int
    step_order: int
    role: Role
    status: StepStatus
    approver: UserOut | None
    comments: str | None
    decided_at: datetime | None


class _MoneyMixin(BaseModel):
    @field_serializer("value", check_fields=False)
    def _money(self, v: Decimal | None):
        return None if v is None else f"{v:.2f}"


class ContractListItem(ORM, _MoneyMixin):
    id: int
    title: str
    contract_type: ContractType
    status: ContractStatus
    value: Decimal | None
    currency: str
    start_date: date | None
    end_date: date | None
    owner: UserOut
    counterparty: CounterpartyOut | None


class ContractOut(ContractListItem):
    auto_renew: bool
    renewal_term_months: int
    notice_period_days: int
    payment_terms: str | None
    approval_round: int
    esign_envelope_id: str | None
    signed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    versions: list[VersionOut]
    approval_steps: list[StepOut]


# --- Approvals --------------------------------------------------------------
class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    comments: str | None = Field(default=None, max_length=5000)


class PendingStepOut(StepOut):
    contract: ContractListItem


# --- Obligations ------------------------------------------------------------
class ObligationCreate(BaseModel):
    description: str = Field(min_length=1)
    due_date: date | None = None
    responsible_id: int | None = None


class ObligationUpdate(BaseModel):
    description: str | None = None
    due_date: date | None = None
    responsible_id: int | None = None
    status: ObligationStatus | None = None


class ObligationOut(ORM):
    id: int
    contract_id: int
    description: str
    due_date: date | None
    status: ObligationStatus
    responsible: UserOut | None


# --- Audit / dashboard / webhooks ---------------------------------------------
class AuditOut(ORM):
    id: int
    action: str
    details: dict | None
    created_at: datetime
    user: UserOut | None


class Summary(BaseModel):
    total: int
    by_status: dict[str, int]
    expiring_90_days: int
    my_pending_approvals: int


class ESignEvent(BaseModel):
    envelope_id: str
    event: Literal["completed", "declined"]


class JobResult(BaseModel):
    expired: list[int]
    renewed: list[int]
    reminders: list[int]


# --- AI assistant ------------------------------------------------------------
class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=50)


class ChatSource(BaseModel):
    contract_id: int
    title: str


class ChatOut(BaseModel):
    answer: str
    refused: bool
    mode: str
    sources: list[ChatSource]


class AssistantStatus(BaseModel):
    mode: Literal["generative", "search"]
    provider: str | None
