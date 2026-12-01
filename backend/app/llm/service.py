"""Assistant service: conversations, chat, and the financial brief."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import analytics
from app.config import settings
from app.llm.client import LlmUnavailableError, get_llm_client
from app.services.llm_endpoints import resolve_config
from app.llm.prompts import BRIEF_PROMPT_TEMPLATE
from app.llm.tools import resolve_date_range
from app.logging_conf import get_logger
from app.models.entities import User
from app.models.llm import AnalysisReport, LlmConversation, LlmMessage

log = get_logger("pecunia.llm.service")


def household_conversations(db: Session, household_id) -> list[LlmConversation]:
    return list(db.scalars(
        select(LlmConversation)
        .where(LlmConversation.household_id == household_id)
        .order_by(LlmConversation.updated_at.desc())
    ).all())


def conversation_messages(db: Session, household_id, conversation_id: str) -> list[LlmMessage]:
    conv = db.get(LlmConversation, uuid.UUID(conversation_id))
    if conv is None or conv.household_id != household_id:
        raise ValueError("Conversation not found")
    return list(db.scalars(
        select(LlmMessage)
        .where(LlmMessage.conversation_id == conv.id)
        .order_by(LlmMessage.created_at)
    ).all())


async def chat(
    db: Session,
    *,
    household_id,
    user: User,
    message: str,
    conversation_id: str | None = None,
) -> dict:
    """One chat turn with tool access, persisted to the conversation log."""
    if conversation_id:
        conv = db.get(LlmConversation, uuid.UUID(conversation_id))
        if conv is None or conv.household_id != household_id:
            raise ValueError("Conversation not found")
    else:
        conv = LlmConversation(
            household_id=household_id, user_id=user.id, model=resolve_config(db).model
        )
        db.add(conv)
        db.flush()
        conv.title = (message[:60] + "…") if len(message) > 60 else message

    db.add(LlmMessage(conversation_id=conv.id, role="user", content=message))
    db.commit()

    prior = conversation_messages(db, household_id, str(conv.id))
    history = [{"role": m.role, "content": m.content} for m in prior if m.role in {"user", "assistant"}]

    client = get_llm_client(db)
    try:
        response = await client.chat_with_tools(
            messages=[*history, {"role": "user", "content": message}],
            household_id=household_id,
            user_id=user.id,
            db=db,
            conversation_id=conv.id,
        )
    except LlmUnavailableError as exc:
        log.warning("llm_unavailable", error=str(exc))
        db.add(LlmMessage(
            conversation_id=conv.id, role="assistant",
            content=(
                "The local LLM (Ollama) is not reachable. Check that Ollama is running "
                "and that a model is pulled (see Settings → LLM). Deterministic analytics "
                "on the dashboard remain available."
            ),
        ))
        db.commit()
        return {
            "conversation_id": str(conv.id),
            "reply": (
                "The local LLM is not reachable. Start Ollama and pull a model "
                "(e.g. `ollama pull llama3.1`), then try again."
            ),
            "llm_available": False,
        }

    assistant_msg = LlmMessage(
        conversation_id=conv.id,
        role="assistant",
        content=response.get("content", ""),
        tool_calls=[{"name": n} for n in response.get("tool_calls_made", [])],
    )
    db.add(assistant_msg)
    db.commit()
    return {
        "conversation_id": str(conv.id),
        "reply": response.get("content", ""),
        "llm_available": True,
    }


def compute_brief_bundle(db: Session, household_id, spec: dict | str | None) -> dict:
    """Deterministic data bundle behind the AI financial brief."""
    start, end = resolve_date_range(spec)
    return {
        "date_range": {"start": start.isoformat(), "end": end.isoformat()},
        "net_worth": analytics.calculate_net_worth(db, household_id),
        "cash_flow": analytics.calculate_cash_flow(db, household_id, start_date=start, end_date=end),
        "savings_rate": analytics.calculate_savings_rate(db, household_id, start_date=start, end_date=end),
        "spending_by_category": analytics.spending_by_category(db, household_id, start_date=start, end_date=end),
        "category_growth": analytics.identify_spending_growth(db, household_id, start_date=start, end_date=end),
        "emergency_fund": analytics.calculate_emergency_fund_position(db, household_id),
        "cash_allocation": analytics.calculate_cash_allocation_summary(db, household_id),
        "data_quality": analytics.generate_data_quality_report(db, household_id),
    }


async def generate_financial_brief(
    db: Session,
    *,
    household_id,
    user: User,
    spec: dict | str | None,
    persist_report: bool = True,
) -> dict:
    """Deterministic bundle → LLM narrative. Returns both; the bundle is the source of truth."""
    bundle = compute_brief_bundle(db, household_id, spec)
    client = get_llm_client(db)
    try:
        response = await client.chat_with_tools(
            messages=[
                {
                    "role": "user",
                    "content": BRIEF_PROMPT_TEMPLATE.format(data_json=json.dumps(bundle, default=str)),
                }
            ],
            household_id=household_id,
            user_id=user.id,
            db=db,
        )
        narrative = response.get("content", "")
    except LlmUnavailableError:
        narrative = (
            "_The local LLM is offline. The deterministic figures below remain authoritative._"
        )

    report = None
    if persist_report:
        report = AnalysisReport(
            household_id=household_id,
            report_type="financial_brief",
            title=f"Financial brief — {datetime.now(UTC).date().isoformat()}",
            date_range=bundle["date_range"],
            content=narrative,
            cited_data=bundle,
            model_name=settings.ollama_model,
            created_by_id=user.id,
        )
        db.add(report)
        db.commit()

    return {
        "report_id": str(report.id) if report else None,
        "narrative": narrative,
        "deterministic_bundle": bundle,
    }
