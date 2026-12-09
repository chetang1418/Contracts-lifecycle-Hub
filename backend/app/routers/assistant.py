"""AI assistant and SOW import endpoints."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db
from ..models import User
from ..schemas import AssistantStatus, ChatIn, ChatOut, ContractOut
from ..services import assistant, sow_import

router = APIRouter(prefix="/api")


@router.get("/assistant/status", response_model=AssistantStatus, tags=["assistant"])
def assistant_status(request: Request, _: User = Depends(get_current_user)):
    llm = request.app.state.llm
    return AssistantStatus(mode="generative" if llm else "search", provider=getattr(llm, "provider", None))


@router.post("/assistant/chat", response_model=ChatOut, tags=["assistant"])
def chat(body: ChatIn, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    result = assistant.answer(db, user, body.message, [t.model_dump() for t in body.history],
                              request.app.state.llm, request.app.state.embedder)
    return ChatOut(answer=result.answer, refused=result.refused, mode=result.mode, sources=result.sources)


@router.post("/sow/extract", tags=["sow"])
async def extract_sow(file: UploadFile = File(...), _: User = Depends(get_current_user)):
    """Read a SOW and propose field values for review. Nothing is saved."""
    data = await file.read()
    return sow_import.extract_draft(file.filename or "document", file.content_type or "", data)


@router.post("/sow/confirm", response_model=ContractOut, status_code=201, tags=["sow"])
async def confirm_sow(request: Request, file: UploadFile = File(...), data: str = Form(...),
                      db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Save the SOW once a person has reviewed and corrected the extracted values."""
    try:
        validated = sow_import.SowConfirm.model_validate_json(data)
    except ValidationError as exc:
        raise HTTPException(422,
                            [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]) from None
    content = await file.read()
    state = request.app.state
    return sow_import.confirm(db, state.storage, state.settings, state.embedder, user,
                              file.filename or "document", file.content_type or "", content, validated)
