"""LLM chat, conversations, reports, and audit-log endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.llm.service import (
    chat,
    conversation_messages,
    generate_financial_brief,
    household_conversations,
)
from app.models.entities import User
from app.models.llm import AnalysisReport, LlmToolAuditLog
from app.schemas.transactions import ChatRequest, ConversationOut, MessageOut
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(prefix="/llm", tags=["llm"])


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[ConversationOut]:
    return [ConversationOut.model_validate(c) for c in household_conversations(db, user.household_id)]


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(
    conversation_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[MessageOut]:
    try:
        messages = conversation_messages(db, user.household_id, str(conversation_id))
    except ValueError as err:
        raise HTTPException(404, "Conversation not found") from err
    return [MessageOut.model_validate(m) for m in messages]


@router.post("/chat")
async def chat_endpoint(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    enforce_csrf(request)
    try:
        return await chat(
            db,
            household_id=user.household_id,
            user=user,
            message=payload.message,
            conversation_id=str(payload.conversation_id) if payload.conversation_id else None,
            context=payload.context,
        )
    except ValueError as err:
        raise HTTPException(404, "Conversation not found") from err


@router.post("/brief")
async def brief_endpoint(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    enforce_csrf(request)
    spec = payload.get("date_range") if isinstance(payload, dict) else None
    return await generate_financial_brief(
        db, household_id=user.household_id, user=user, spec=spec, persist_report=True
    )


@router.get("/reports")
def list_reports(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict]:
    reports = db.scalars(
        select(AnalysisReport)
        .where(AnalysisReport.household_id == user.household_id)
        .order_by(AnalysisReport.created_at.desc())
        .limit(50)
    ).all()
    return [
        {
            "id": str(r.id),
            "report_type": r.report_type,
            "title": r.title,
            "date_range": r.date_range,
            "content": r.content,
            "model_name": r.model_name,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in reports
    ]


@router.get("/audit-log")
def audit_log(
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
    limit: int = 100,
) -> list[dict]:
    """Tool-call audit trail for this household."""
    rows = db.scalars(
        select(LlmToolAuditLog)
        .where(LlmToolAuditLog.user_id == user.id)
        .order_by(LlmToolAuditLog.created_at.desc())
        .limit(min(limit, 500))
    ).all()
    return [
        {
            "id": str(r.id),
            "conversation_id": str(r.conversation_id) if r.conversation_id else None,
            "tool_name": r.tool_name,
            "tool_input": r.tool_input,
            "tool_output_summary": r.tool_output_summary,
            "is_error": r.is_error,
            "duration_ms": r.duration_ms,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
