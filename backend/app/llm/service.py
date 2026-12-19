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
from app.llm.prompts import (
    ADVISOR_PROMPT_TEMPLATE,
    ADVISOR_SYSTEM_ADDENDUM,
    BRIEF_PROMPT_TEMPLATE,
    SCREEN_CONTEXT_SYSTEM_ADDENDUM,
)
from app.llm.tools import resolve_date_range
from app.logging_conf import get_logger
from app.models.entities import User
from app.models.llm import AnalysisReport, LlmConversation, LlmMessage
from app.services.llm_endpoints import resolve_config

log = get_logger("pecunia.llm.service")


def household_conversations(db: Session, household_id) -> list[LlmConversation]:
    return list(
        db.scalars(
            select(LlmConversation)
            .where(LlmConversation.household_id == household_id)
            .order_by(LlmConversation.updated_at.desc())
        ).all()
    )


def conversation_messages(db: Session, household_id, conversation_id: str) -> list[LlmMessage]:
    conv = db.get(LlmConversation, uuid.UUID(conversation_id))
    if conv is None or conv.household_id != household_id:
        raise ValueError("Conversation not found")
    return list(
        db.scalars(
            select(LlmMessage)
            .where(LlmMessage.conversation_id == conv.id)
            .order_by(LlmMessage.created_at)
        ).all()
    )


def _sanitize_context(value, depth: int = 0):
    """Keep only small JSON-safe data; strings are bounded and control characters removed."""
    if depth > 4:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        cleaned = "".join(ch for ch in value if ch in "\n\t" or ord(ch) >= 32)
        return cleaned[:240]
    if isinstance(value, list):
        return [_sanitize_context(v, depth + 1) for v in value[:20]]
    if isinstance(value, dict):
        out = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 20:
                break
            clean_key = str(key)[:60]
            out[clean_key] = _sanitize_context(item, depth + 1)
        return out
    return None


def _context_system_extra(context: dict | None) -> str:
    if not isinstance(context, dict) or not context:
        return ""
    sanitized = _sanitize_context(context)
    if not sanitized:
        return ""
    encoded = json.dumps(sanitized, default=str, separators=(",", ":"))[:2400]
    return SCREEN_CONTEXT_SYSTEM_ADDENDUM.format(context_json=encoded)


async def chat(
    db: Session,
    *,
    household_id,
    user: User,
    message: str,
    conversation_id: str | None = None,
    context: dict | None = None,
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
    history = [
        {"role": m.role, "content": m.content} for m in prior if m.role in {"user", "assistant"}
    ]

    client = get_llm_client(db)
    try:
        response = await client.chat_with_tools(
            messages=[*history, {"role": "user", "content": message}],
            household_id=household_id,
            user_id=user.id,
            db=db,
            conversation_id=conv.id,
            system_extra=_context_system_extra(context),
        )
    except LlmUnavailableError as exc:
        log.warning("llm_unavailable", error=str(exc))
        db.add(
            LlmMessage(
                conversation_id=conv.id,
                role="assistant",
                content=(
                    "The local LLM (Ollama) is not reachable. Check that Ollama is running "
                    "and that a model is pulled (see Settings → LLM). Deterministic analytics "
                    "on the dashboard remain available."
                ),
            )
        )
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
        "cash_flow": analytics.calculate_cash_flow(
            db, household_id, start_date=start, end_date=end
        ),
        "savings_rate": analytics.calculate_savings_rate(
            db, household_id, start_date=start, end_date=end
        ),
        "spending_by_category": analytics.spending_by_category(
            db, household_id, start_date=start, end_date=end
        ),
        "category_growth": analytics.identify_spending_growth(
            db, household_id, start_date=start, end_date=end
        ),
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
                    "content": BRIEF_PROMPT_TEMPLATE.format(
                        data_json=json.dumps(bundle, default=str)
                    ),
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


ADVISOR_FOCUSES = ("spending", "allocation", "tax", "both", "all")


async def generate_advisor_report(
    db: Session,
    *,
    household_id,
    user: User,
    focus: str = "both",
    persist_report: bool = True,
) -> dict:
    """Run the two advisor analytics, then let the local model narrate them.

    The analytics are the source of truth: they are computed deterministically
    and returned alongside the narrative, so the UI can show the numbers even
    when the model is offline or wrong.
    """
    if focus not in ADVISOR_FOCUSES:
        raise ValueError(f"Unknown focus: {focus}")

    from app.analytics import (
        build_allocation_plan,
        identify_savings_opportunities,
        identify_tax_break_opportunities,
    )
    from app.analytics.base import AnalyticsError
    from app.services.household_profile import derived_profile

    bundle: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "focus": focus,
        "profile": derived_profile(db, household_id),
    }
    if focus in ("spending", "both", "all"):
        bundle["spending"] = identify_savings_opportunities(db, household_id)
    if focus in ("allocation", "both", "all"):
        try:
            bundle["allocation"] = build_allocation_plan(db, household_id)
        except AnalyticsError as exc:
            bundle["allocation"] = {"error": str(exc)}
    if focus in ("tax", "all"):
        try:
            bundle["tax"] = identify_tax_break_opportunities(db, household_id)
        except ValueError as exc:
            bundle["tax"] = {"error": str(exc)}

    client = get_llm_client(db)
    model_name = resolve_config(db).model
    try:
        response = await client.chat_with_tools(
            messages=[
                {
                    "role": "user",
                    "content": ADVISOR_PROMPT_TEMPLATE.format(
                        focus=focus, data_json=json.dumps(bundle, default=str)
                    ),
                }
            ],
            household_id=household_id,
            user_id=user.id,
            db=db,
            system_extra=ADVISOR_SYSTEM_ADDENDUM,
        )
        narrative = response.get("content", "")
        llm_available = True
        if not narrative.strip():
            narrative = (
                "_The local model returned an empty answer for this request. The "
                "deterministic figures below are unchanged and complete; try the "
                "review again, or ask the assistant a narrower question._"
            )
    except LlmUnavailableError:
        narrative = (
            "_The local LLM is offline. The deterministic figures below remain "
            "authoritative; start the model server and run the review again for "
            "the written analysis._"
        )
        llm_available = False

    report = None
    if persist_report:
        label = {
            "spending": "spending review",
            "allocation": "allocation plan",
            "tax": "tax review",
            "both": "review",
            "all": "full review",
        }
        report = AnalysisReport(
            household_id=household_id,
            report_type="advisor",
            title=f"Advisor {label[focus]} — {datetime.now(UTC).date().isoformat()}",
            date_range=(
                bundle["tax"]["date_range"]
                if "tax" in bundle and "date_range" in bundle["tax"]
                else {
                    "start": bundle["profile"].get("as_of"),
                    "end": bundle["profile"].get("as_of"),
                }
            ),
            content=narrative,
            cited_data=bundle,
            model_name=model_name,
            created_by_id=user.id,
        )
        db.add(report)
        db.commit()

    return {
        "report_id": str(report.id) if report else None,
        "narrative": narrative,
        "llm_available": llm_available,
        "model_name": model_name,
        "deterministic_bundle": bundle,
    }
