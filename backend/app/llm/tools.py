"""Restricted read-only tool gateway for the local LLM.

Each tool:
  - is a thin wrapper over a deterministic analytics function,
  - receives (db, household_id, user_id, arguments),
  - returns a JSON-serializable payload with the analytics envelope,
  - is audited in llm_tool_audit_log.

The LLM gets NO database credentials, shell access, arbitrary SQL, or
unrestricted HTTP. These tools are its only window into the data.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import analytics
from app.logging_conf import get_logger
from app.models.llm import LlmToolAuditLog
from app.models.transactions import Transaction

log = get_logger("pecunia.llm.tools")

# ---------------------------------------------------------------------------
# Date-range presets (deterministic, resolved server-side)
# ---------------------------------------------------------------------------

PRESETS: dict[str, Callable[[date], tuple[date, date]]] = {}


def _month_range(today: date, offset: int) -> tuple[date, date]:
    import calendar
    year, month = today.year, today.month
    month += offset
    while month <= 0:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    return start, end


def _preset_this_month(today: date) -> tuple[date, date]:
    return today.replace(day=1), today


def _preset_last_month(today: date) -> tuple[date, date]:
    return _month_range(today, -1)


def _preset_last_3_months(today: date) -> tuple[date, date]:
    start = _month_range(today, -2)[0]
    return start, today


def _preset_ytd(today: date) -> tuple[date, date]:
    return date(today.year, 1, 1), today


def _preset_last_12_months(today: date) -> tuple[date, date]:
    start = _month_range(today, -11)[0]
    return start, today


PRESETS = {
    "this_month": _preset_this_month,
    "last_month": _preset_last_month,
    "last_3_months": _preset_last_3_months,
    "ytd": _preset_ytd,
    "last_12_months": _preset_last_12_months,
}


def resolve_date_range(spec: dict | str | None) -> tuple[date, date]:
    """Resolve a date_range spec to concrete dates. Accepts presets or {start, end}."""
    today = datetime.now(UTC).date()
    if isinstance(spec, str) and spec in PRESETS:
        return PRESETS[spec](today)
    if isinstance(spec, dict):
        start = spec.get("start")
        end = spec.get("end")
        if start and end:
            return date.fromisoformat(str(start)), date.fromisoformat(str(end))
        preset = spec.get("preset")
        if preset and preset in PRESETS:
            return PRESETS[preset](today)
    # Default: last 3 months.
    return PRESETS["last_3_months"](today)


def _compact(result: dict) -> dict:
    """Trim an analytics envelope for LLM consumption while keeping traceability."""
    return {
        "calculation": result.get("name"),
        "date_range": result.get("date_range"),
        "metrics": result.get("metrics"),
        "caveats": result.get("caveats"),
        "methodology": result.get("methodology"),
        "included_accounts": [a.get("name") for a in result.get("included_accounts", [])],
    }


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

ToolFn = Callable[[Session, Any, Any, dict], dict]


def _get_household_overview(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    net_worth = analytics.calculate_net_worth(db, household_id)
    cash_flow = analytics.calculate_cash_flow(db, household_id, start_date=start, end_date=end)
    savings = analytics.calculate_savings_rate(db, household_id, start_date=start, end_date=end)
    quality = analytics.generate_data_quality_report(db, household_id)
    return {
        "net_worth": _compact(net_worth),
        "cash_flow": _compact(cash_flow),
        "savings_rate": _compact(savings),
        "data_quality": _compact(quality),
    }


def _get_cash_flow_summary(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    return _compact(analytics.calculate_cash_flow(db, household_id, start_date=start, end_date=end))


def _get_spending_by_category(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    result = analytics.spending_by_category(db, household_id, start_date=start, end_date=end)
    limit = args.get("limit", 15)
    result["metrics"]["categories"] = result["metrics"]["categories"][:limit]
    return _compact(result)


def _get_spending_by_merchant(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    limit = args.get("limit", 15)
    return _compact(analytics.spending_by_merchant(
        db, household_id, start_date=start, end_date=end,
        category_id=args.get("category_id"), limit=limit,
    ))


def _get_category_changes(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    comparison = args.get("comparison_range", "previous_period")
    return _compact(analytics.identify_spending_growth(
        db, household_id, start_date=start, end_date=end, comparison_range=comparison
    ))


def _get_top_transactions(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    limit = args.get("limit", 20)
    stmt = select(Transaction).where(
        Transaction.household_id == household_id,
        Transaction.posted_date >= start,
        Transaction.posted_date <= end,
        Transaction.is_transfer.is_(False),
        Transaction.status == "posted",
    ).order_by(Transaction.amount.asc())
    if args.get("category_id"):
        stmt = stmt.where(Transaction.category_id == args["category_id"])
    txns = db.scalars(stmt.limit(limit)).all()
    return {
        "calculation": "get_top_transactions",
        "date_range": {"start": start.isoformat(), "end": end.isoformat()},
        "metrics": {
            "transactions": [
                {
                    "id": str(t.id),
                    "posted_date": t.posted_date.isoformat(),
                    "amount": float(t.amount),
                    "merchant": t.merchant.name if t.merchant else (t.payee or "unknown"),
                    "category": t.category.name if t.category else None,
                }
                for t in txns
            ]
        },
        "caveats": ["Large transactions are sorted by amount; transfers and pending items excluded."],
        "methodology": "Non-transfer posted transactions in the period, ordered by amount ascending (largest expenses first).",
        "included_accounts": [],
    }


def _get_recurring_expenses(db, household_id, _user_id, args) -> dict:
    return _compact(analytics.detect_recurring_expenses(db, household_id))


def _get_cash_reserve_status(db, household_id, _user_id, args) -> dict:
    return _compact(analytics.calculate_emergency_fund_position(
        db, household_id, target_months=args.get("target_months")
    ))


def _get_cash_allocation_summary(db, household_id, _user_id, args) -> dict:
    return _compact(analytics.calculate_cash_allocation_summary(db, household_id))


def _get_net_worth_history(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    return _compact(analytics.calculate_net_worth_history(
        db, household_id, start_date=start, end_date=end, interval=args.get("interval", "monthly")
    ))


def _get_asset_allocation(db, household_id, _user_id, args) -> dict:
    return _compact(analytics.calculate_asset_allocation(db, household_id))


def _get_allocation_drift(db, household_id, _user_id, args) -> dict:
    return _compact(analytics.calculate_allocation_drift(db, household_id))


def _get_investment_performance(db, household_id, _user_id, args) -> dict:
    start, end = resolve_date_range(args.get("date_range"))
    return _compact(analytics.calculate_investment_performance(
        db, household_id, start=start, end=end
    ))


def _get_budget_status(db, household_id, _user_id, args) -> dict:
    month = args.get("month")
    parsed = date.fromisoformat(month) if month else None
    return _compact(analytics.calculate_budget_status(db, household_id, month=parsed))


def _get_financial_goals(db, household_id, _user_id, args) -> dict:
    """Goals with measured progress, not just the configured targets."""
    return _compact(analytics.calculate_goal_progress(db, household_id))


def _get_data_quality_status(db, household_id, _user_id, args) -> dict:
    return _compact(analytics.generate_data_quality_report(db, household_id))


def _get_household_profile(db, household_id, _user_id, args) -> dict:
    """The assumptions the allocation plan is built from."""
    from app.services.household_profile import derived_profile

    return _compact(derived_profile(db, household_id))


def _get_savings_opportunities(db, household_id, _user_id, args) -> dict:
    """Ledger-derived places where spending could be reduced."""
    lookback = int(args.get("lookback_months") or 12)
    return _compact(analytics.identify_savings_opportunities(db, household_id, lookback_months=lookback))


def _get_allocation_plan(db, household_id, _user_id, args) -> dict:
    """Cash buckets, monthly waterfall, and the historical-risk target mix."""
    return _compact(analytics.build_allocation_plan(db, household_id))


def _get_tax_break_opportunities(db, household_id, _user_id, args) -> dict:
    """Federal tax breaks matched to the household's recorded facts."""
    tax_year = args.get("tax_year")
    return _compact(
        analytics.identify_tax_break_opportunities(
            db,
            household_id,
            tax_year=int(tax_year) if tax_year else None,
        )
    )


TOOL_REGISTRY: dict[str, ToolFn] = {
    "get_household_overview": _get_household_overview,
    "get_cash_flow_summary": _get_cash_flow_summary,
    "get_spending_by_category": _get_spending_by_category,
    "get_spending_by_merchant": _get_spending_by_merchant,
    "get_category_changes": _get_category_changes,
    "get_top_transactions": _get_top_transactions,
    "get_recurring_expenses": _get_recurring_expenses,
    "get_cash_reserve_status": _get_cash_reserve_status,
    "get_cash_allocation_summary": _get_cash_allocation_summary,
    "get_net_worth_history": _get_net_worth_history,
    "get_asset_allocation": _get_asset_allocation,
    "get_allocation_drift": _get_allocation_drift,
    "get_investment_performance": _get_investment_performance,
    "get_budget_status": _get_budget_status,
    "get_financial_goals": _get_financial_goals,
    "get_data_quality_status": _get_data_quality_status,
    "get_household_profile": _get_household_profile,
    "get_savings_opportunities": _get_savings_opportunities,
    "get_allocation_plan": _get_allocation_plan,
    "get_tax_break_opportunities": _get_tax_break_opportunities,
}

# ---------------------------------------------------------------------------
# Ollama tool schemas
# ---------------------------------------------------------------------------

_DATE_RANGE_SCHEMA = {
    "type": "object",
    "description": "Time period. Use a preset name or explicit start/end dates (YYYY-MM-DD).",
    "properties": {
        "preset": {
            "type": "string",
            "enum": ["this_month", "last_month", "last_3_months", "ytd", "last_12_months"],
        },
        "start": {"type": "string", "description": "YYYY-MM-DD"},
        "end": {"type": "string", "description": "YYYY-MM-DD"},
    },
}


def _schema(description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "description": description,
        "properties": properties,
        "required": required or [],
    }


TOOL_DEFINITIONS: list[dict] = [
    {"name": "get_household_overview", "description": "Current net worth, cash flow, savings rate and data quality for a period.", "parameters": _schema("Overview of the household finances for a date range.", {"date_range": _DATE_RANGE_SCHEMA})},
    {"name": "get_cash_flow_summary", "description": "Income, expenses, and net cash flow for a period (transfers excluded).", "parameters": _schema("Cash flow for a date range.", {"date_range": _DATE_RANGE_SCHEMA})},
    {"name": "get_spending_by_category", "description": "Spending totals by category for a period.", "parameters": _schema("Category spending.", {"date_range": _DATE_RANGE_SCHEMA, "limit": {"type": "integer", "description": "Max categories, default 15."}})},
    {"name": "get_spending_by_merchant", "description": "Spending totals by merchant/payee, optionally filtered by category.", "parameters": _schema("Merchant spending.", {"date_range": _DATE_RANGE_SCHEMA, "category_id": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "get_category_changes", "description": "Categories growing/shrinking vs the previous equivalent period or prior year.", "parameters": _schema("Category changes.", {"date_range": _DATE_RANGE_SCHEMA, "comparison_range": {"type": "string", "enum": ["previous_period", "previous_year"]}})},
    {"name": "get_top_transactions", "description": "Largest transactions in a period (optionally by category).", "parameters": _schema("Top transactions.", {"date_range": _DATE_RANGE_SCHEMA, "category_id": {"type": "string"}, "limit": {"type": "integer"}})},
    {"name": "get_recurring_expenses", "description": "Detected recurring expense candidates and confirmed rules.", "parameters": _schema("Recurring expenses.", {})},
    {"name": "get_cash_reserve_status", "description": "Emergency-fund position vs target months of essential expenses.", "parameters": _schema("Cash reserve status.", {"target_months": {"type": "number"}})},
    {"name": "get_cash_allocation_summary", "description": "Cash distribution across checking, savings, money market, CDs and brokerage.", "parameters": _schema("Cash allocation.", {})},
    {"name": "get_net_worth_history", "description": "Net worth time series over a date range.", "parameters": _schema("Net worth history.", {"date_range": _DATE_RANGE_SCHEMA, "interval": {"type": "string", "enum": ["daily", "weekly", "monthly", "quarterly"]}})},
    {"name": "get_asset_allocation", "description": "Current investable asset allocation by asset class and security.", "parameters": _schema("Asset allocation.", {})},
    {"name": "get_allocation_drift", "description": "Actual allocation vs user-configured targets (percentage-point drift).", "parameters": _schema("Allocation drift.", {})},
    {"name": "get_budget_status", "description": "Monthly spending budgets compared with actual spending: spent, remaining, pace and over-budget flags.", "parameters": _schema("Budget status for a month (defaults to the current month).", {"month": {"type": "string", "description": "Any date in the month, YYYY-MM-DD. Omit for the current month."}})},
    {"name": "get_investment_performance", "description": "Investment cost basis, unrealized and realized gains, contributions vs. market growth, and time- and money-weighted returns.", "parameters": _schema("Investment performance for a date range.", {"date_range": _DATE_RANGE_SCHEMA})},
    {"name": "get_financial_goals", "description": "Financial goals with measured progress: target, current balance of the linked account, remaining amount, required monthly saving, recent average saving and on-track/behind/reached state.", "parameters": _schema("Financial goal progress.", {})},
    {"name": "get_data_quality_status", "description": "Data freshness and coverage report.", "parameters": _schema("Data quality.", {})},
    {"name": "get_household_profile", "description": "Advisor assumptions derived from the ledger: age, years to retirement, risk tolerance, monthly income, essential spending, monthly surplus, checking/savings/invested balances, and the source of each figure.", "parameters": _schema("Household profile used by the allocation plan.", {})},
    {"name": "get_savings_opportunities", "description": "Ledger-derived savings opportunities: recurring discretionary charges, overlapping services, categories that grew year over year, fees, and high-frequency categories. Each row carries evidence, a scenario, and conservative vs full annual totals.", "parameters": _schema("Savings opportunities.", {"lookback_months": {"type": "integer", "description": "Months of history to analyse, default 12."}})},
    {"name": "get_allocation_plan", "description": "Data-driven allocation plan: checking and emergency-fund dollar targets, a target allocation by account type (checking, high-yield savings, taxable S&P 500 index, retirement), cash surplus, the monthly funding waterfall, and a bootstrap projection in real dollars. The historical stock/bond mix behind the projection is not a recommendation.", "parameters": _schema("Allocation plan across cash and investment accounts.", {})},
    {"name": "get_tax_break_opportunities", "description": "Federal tax breaks from the everytaxbreak.com 2026 catalog, matched to the household's profile, balances, properties, spending categories, and investment income. Each match returns a confidence tier (high/medium/review), the evidence that triggered it, its deadline, and its IRC section. Catalog 'up to' amounts are top-rate illustrations, not household savings.", "parameters": _schema("Tax breaks worth checking.", {"tax_year": {"type": "integer", "description": "Tax year, default the current year."}})},
]


def ollama_tool_definitions() -> list[dict]:
    return [
        {"type": "function", "function": {
            "name": t["name"],
            "description": t["description"],
            "parameters": t["parameters"],
        }}
        for t in TOOL_DEFINITIONS
    ]


# ---------------------------------------------------------------------------
# Execution + audit
# ---------------------------------------------------------------------------

def execute_tool(
    db: Session,
    *,
    tool_name: str,
    arguments: dict,
    household_id,
    user_id,
    conversation_id: uuid.UUID | None = None,
) -> dict:
    """Execute one tool with auditing. Raises KeyError/ValueError on bad input."""
    if tool_name not in TOOL_REGISTRY:
        raise KeyError(f"Unknown tool: {tool_name}")
    started = time.monotonic()
    error_msg = None
    output: dict = {}
    try:
        output = TOOL_REGISTRY[tool_name](db, household_id, user_id, arguments)
        if not isinstance(output, dict):
            output = {"value": output}
    except Exception as exc:  # audit every failure
        error_msg = f"{type(exc).__name__}: {exc}"
        output = {"error": error_msg}
        log.warning("llm_tool_failed", tool=tool_name, error=error_msg)
    finally:
        duration = int((time.monotonic() - started) * 1000)
        summary = _summarize_output(output)
        db.add(LlmToolAuditLog(
            conversation_id=conversation_id,
            user_id=user_id,
            tool_name=tool_name,
            tool_input=arguments,
            tool_output_summary=summary,
            is_error=error_msg is not None,
            error_message=error_msg,
            duration_ms=duration,
        ))
        db.commit()
    return output


def _summarize_output(output: dict, max_len: int = 4000) -> dict | None:
    try:
        text = json.dumps(output, default=str)
        if len(text) > max_len:
            return {"truncated": True, "preview": text[:max_len]}
        return {"json": text}
    except Exception:
        return None
