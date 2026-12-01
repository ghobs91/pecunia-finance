"""Deterministic analytics — public API.

All household financial numbers must come from these functions. The LLM
layer and the dashboard read the same endpoints.
"""

from app.analytics.assets import calculate_asset_summary
from app.analytics.cashflow import calculate_cash_flow, calculate_savings_rate
from app.analytics.data_quality import generate_data_quality_report
from app.analytics.investments import calculate_allocation_drift, calculate_asset_allocation
from app.analytics.monthly import spending_monthly_by_category
from app.analytics.networth import calculate_net_worth, calculate_net_worth_history
from app.analytics.alerts import generate_alerts
from app.analytics.budgets import calculate_budget_status
from app.analytics.goals import calculate_goal_progress
from app.analytics.income_allocation import calculate_income_allocation
from app.analytics.performance import calculate_investment_performance
from app.analytics.recurring import detect_recurring_expenses
from app.analytics.reserves import (
    calculate_cash_allocation_summary,
    calculate_emergency_fund_position,
    project_month_end_cash_balance,
)
from app.analytics.spending import (
    calculate_essential_monthly_spend,
    category_trend,
    detect_unusual_transactions,
    identify_spending_concentration,
    identify_spending_growth,
    spending_by_category,
    spending_by_merchant,
    spending_category_merchant_flows,
)

__all__ = [
    "calculate_allocation_drift",
    "calculate_asset_allocation",
    "calculate_asset_summary",
    "calculate_cash_allocation_summary",
    "calculate_cash_flow",
    "calculate_emergency_fund_position",
    "generate_alerts",
    "calculate_budget_status",
    "calculate_goal_progress",
    "calculate_income_allocation",
    "calculate_investment_performance",
    "calculate_essential_monthly_spend",
    "calculate_net_worth",
    "calculate_net_worth_history",
    "calculate_savings_rate",
    "category_trend",
    "detect_recurring_expenses",
    "detect_unusual_transactions",
    "generate_data_quality_report",
    "identify_spending_concentration",
    "identify_spending_growth",
    "project_month_end_cash_balance",
    "spending_by_category",
    "spending_by_merchant",
    "spending_category_merchant_flows",
    "spending_monthly_by_category",
]
