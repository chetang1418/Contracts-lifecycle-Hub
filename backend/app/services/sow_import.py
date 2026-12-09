"""SOW import with a human in the loop.

1. extract_draft: read the document (text layer or OCR) and propose field values. Nothing is saved.
2. A person reviews and corrects the draft on screen, ticks "reviewed", and saves.
3. confirm: creates the contract (status draft), attaches the original file, indexes its text in
   the knowledge layer, turns deliverables into obligations, and audits which fields were edited.
"""
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..adapters import Storage
from ..config import Settings
from ..documents import IMAGE_EXTENSIONS, ExtractedText, extract_text
from ..errors import UnsupportedMediaType
from ..knowledge import Embedder
from ..models import Contract, ContractType, Counterparty, Obligation, User
from ..sow_parser import parse_sow
from . import workflow

SOW_EXTENSIONS = {".pdf", ".docx"} | IMAGE_EXTENSIONS
TEXT_PREVIEW_CHARS = 6000


def _check_type(filename: str) -> None:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SOW_EXTENSIONS:
        raise UnsupportedMediaType(f"Unsupported file type '{ext or filename}'. Upload a PDF, Word (.docx) "
                                   "or image (PNG/JPG/TIFF) SOW.")


def extract_draft(filename: str, content_type: str, data: bytes) -> dict:
    _check_type(filename)
    extracted = extract_text(filename, content_type, data)
    draft = parse_sow(extracted.text)
    warning = None
    if not extracted.text.strip():
        warning = "No text could be read from this file. Please fill in the fields manually."
    return {
        "filename": filename,
        "method": extracted.method,
        "pages": extracted.pages,
        "fields": {name: {"value": f.value, "evidence": f.evidence} for name, f in draft.fields.items()},
        "deliverables": draft.deliverables,
        "missing": draft.missing,
        "text_preview": extracted.text[:TEXT_PREVIEW_CHARS],
        "warning": warning,
    }


class SowConfirm(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    counterparty_name: str | None = Field(default=None, max_length=255)
    value: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str = Field(default="GBP", min_length=3, max_length=3)
    start_date: date | None = None
    end_date: date | None = None
    notice_period_days: int = Field(default=30, ge=0, le=730)
    payment_terms: str | None = Field(default=None, max_length=255)
    deliverables: list[str] = Field(default_factory=list, max_length=100)
    edited_fields: list[str] = Field(default_factory=list)
    reviewed: bool

    @field_validator("reviewed")
    @classmethod
    def _must_be_reviewed(cls, v: bool) -> bool:
        if not v:
            raise ValueError("A person must review the extracted data before it is saved")
        return v


def _counterparty(db: Session, name: str | None) -> int | None:
    if not name or not name.strip():
        return None
    existing = db.scalar(select(Counterparty).where(func.lower(Counterparty.name) == name.strip().lower()))
    if existing:
        return existing.id
    cp = Counterparty(name=name.strip())
    db.add(cp)
    db.flush()
    return cp.id


def confirm(db: Session, storage: Storage, settings: Settings, embedder: Embedder, user: User,
            filename: str, content_type: str, data: bytes, validated: SowConfirm) -> Contract:
    _check_type(filename)
    if validated.start_date and validated.end_date and validated.end_date < validated.start_date:
        from ..errors import Unprocessable

        raise Unprocessable("end_date must be on or after start_date")
    extracted: ExtractedText = extract_text(filename, content_type, data)
    contract = workflow.create_contract(db, user, {
        "title": validated.title,
        "contract_type": ContractType.SOW,
        "counterparty_id": _counterparty(db, validated.counterparty_name),
        "value": validated.value,
        "currency": validated.currency.upper(),
        "start_date": validated.start_date,
        "end_date": validated.end_date,
        "notice_period_days": validated.notice_period_days,
        "payment_terms": validated.payment_terms,
    })
    workflow.add_version(db, storage, settings, user, contract, filename, content_type, data,
                         embedder=embedder, extracted=extracted)
    for item in validated.deliverables:
        if item.strip():
            db.add(Obligation(contract_id=contract.id, description=f"Deliverable: {item.strip()}"))
    workflow.audit(db, contract.id, "created_from_sow", user, extraction_method=extracted.method,
                   edited_fields=sorted(set(validated.edited_fields)),
                   deliverables=len([d for d in validated.deliverables if d.strip()]))
    db.commit()
    db.refresh(contract)
    return contract
