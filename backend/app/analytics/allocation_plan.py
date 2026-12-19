"""Deterministic allocation plan across checking, savings, and investments.

The plan is built in this order, and each step only uses numbers from an
earlier step:

1. **Cash floor** — checking covers bill timing, savings covers the emergency
   fund. Both are measured against essential spending, not total spending.
2. **Account allocation** — the target mix is by account type: checking,
   high-yield savings, a taxable S&P 500 index fund, and retirement accounts.
   Cash above the two cash targets is assigned to the taxable index bucket;
   investment balances stay in the account type that already holds them.
3. **Risk target** — age, years to retirement, risk tolerance, and dependents
   set a target volatility. The historical frontier picks the return/risk
   assumption used by the projection; its stock/bond weights are not shown as
   advice because the household plan is expressed by account, not by security.
4. **Goal funding** — the monthly surplus fills the emergency-fund gap, then
   dated goals in deadline order, then long-term investing.
5. **Projection** — the historical mix behind the return assumption is projected
   in real dollars with a block bootstrap over 1928–2025, alongside an all-cash
   comparison.

All market statistics come from `app.market.history`, which is a committed
snapshot of Damodaran's annual return series. Nothing here is a forecast.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    AnalyticsError,
    account_dict,
    money,
    safe_div,
    scope_accounts,
    today_utc,
)
from app.analytics.goals import calculate_goal_progress
from app.market import history as market
from app.services.household_profile import derived_profile

# Horizon bands: how much of the risk budget a long horizon can carry. These
# are policy, stated in the methodology and exposed in the payload.
_HORIZON_BANDS = (
    (25, 1.00, "25+ years to retirement"),
    (15, 0.85, "15–25 years to retirement"),
    (10, 0.70, "10–15 years to retirement"),
    (5, 0.50, "5–10 years to retirement"),
    (0, 0.30, "under 5 years to retirement"),
)
_TOLERANCE_MULTIPLIER = {"conservative": 0.70, "moderate": 1.00, "aggressive": 1.20}
_MAX_TARGET_VOLATILITY = 0.18
_MIN_TARGET_VOLATILITY = 0.05
_DEPENDENT_VOLATILITY_PENALTY = 0.01
_EF_FILL_MONTHS = 12
_BOOTSTRAP_PATHS = 2000

# The plan is expressed by account type, not by stock/bond sleeve. These are
# the labels the UI and the narrative use.
_ACCOUNT_BUCKETS = {
    "checking": "Checking",
    "high_yield_savings": "High-yield savings",
    "taxable_index": "S&P 500 index (taxable)",
    "retirement": "Retirement accounts",
    "other_invested": "HSA / other invested",
}
_PLAN_ACCOUNT_TYPES = [
    "checking",
    "savings",
    "money_market",
    "certificate_of_deposit",
    "brokerage",
    "retirement",
    "hsa",
]


def _horizon_band(years: int) -> tuple[float, str]:
    for threshold, factor, label in _HORIZON_BANDS:
        if years >= threshold:
            return factor, label
    return 0.30, "under 5 years to retirement"


def _target_volatility(years_to_retirement: int, risk_tolerance: str, dependents: int) -> dict:
    factor, band = _horizon_band(years_to_retirement)
    tolerance = _TOLERANCE_MULTIPLIER.get(risk_tolerance, 1.0)
    raw = _MAX_TARGET_VOLATILITY * factor * tolerance
    raw -= _DEPENDENT_VOLATILITY_PENALTY * min(max(dependents, 0), 5)
    target = max(_MIN_TARGET_VOLATILITY, min(_MAX_TARGET_VOLATILITY, raw))
    return {
        "target_volatility": round(target, 4),
        "horizon_band": band,
        "horizon_factor": factor,
        "tolerance_multiplier": tolerance,
        "max_volatility": _MAX_TARGET_VOLATILITY,
        "min_volatility": _MIN_TARGET_VOLATILITY,
        "dependent_penalty": round(_DEPENDENT_VOLATILITY_PENALTY * min(max(dependents, 0), 5), 4),
    }


def _invested_by_account_type(profile: dict) -> dict[str, float]:
    """Current investment balances grouped by account type."""
    totals: dict[str, float] = {}
    for row in profile["accounts"]["invested"]:
        totals[row["type"]] = totals.get(row["type"], 0.0) + float(row["balance"] or 0.0)
    return totals


def _account_allocation(
    profile: dict, checking_target: float, savings_target: float, deployable: float
) -> dict:
    """Target dollars and shares for the account buckets.

    Checking and savings have policy dollar targets. The taxable index bucket
    receives the brokerage balance plus cash above both cash targets, because
    that cash is the part the plan says to invest. Retirement and HSA balances
    have no policy target: they stay in the accounts that already hold them, so
    their target equals their current balance. The allocation therefore never
    implies a stock/bond split or a transfer out of retirement.
    """
    by_type = _invested_by_account_type(profile)
    retirement = by_type.get("retirement", 0.0)
    brokerage = by_type.get("brokerage", 0.0)
    other_invested = by_type.get("hsa", 0.0)

    rows: list[tuple[str, float, float]] = [
        ("checking", profile["checking_balance"], checking_target),
        ("high_yield_savings", profile["savings_balance"], savings_target),
        ("taxable_index", brokerage, brokerage + deployable),
        ("retirement", retirement, retirement),
    ]
    if other_invested > 0.005:
        rows.append(("other_invested", other_invested, other_invested))

    current_total = sum(current for _, current, _ in rows)
    target_total = sum(target for _, _, target in rows)
    buckets = []
    for key, current, target in rows:
        buckets.append(
            {
                "key": key,
                "label": _ACCOUNT_BUCKETS[key],
                "current": money(current),
                "target": money(target),
                "change": money(target - current),
                "current_share": round(current / current_total, 4) if current_total else 0.0,
                "target_share": round(target / target_total, 4) if target_total else 0.0,
                "drift": (
                    round(target / target_total - current / current_total, 4)
                    if current_total and target_total
                    else 0.0
                ),
            }
        )
    return {
        "buckets": buckets,
        "total_current": money(current_total),
        "total_target": money(target_total),
        "note": (
            "Checking and savings are policy targets: "
            f"{profile['checking_buffer_months']:g} month(s) of bills and "
            f"{profile['target_emergency_months']:g} months of essentials. "
            "Cash above both targets is assigned to the taxable S&P 500 bucket. "
            "That bucket is modeled as a broad index; current brokerage holdings "
            "are not classified. "
            "Retirement and HSA balances stay in the accounts that already hold "
            "them; this plan does not recommend a stock or bond mix inside them."
        ),
    }


def _future_value(initial: float, monthly: float, years: float, annual_rate: float) -> float:
    if annual_rate <= -1:
        return initial
    growth = (1 + annual_rate) ** years
    if abs(annual_rate) < 1e-9:
        return initial + monthly * 12 * years
    # Monthly contributions, compounded annually (conservative vs monthly compounding).
    return initial * growth + monthly * 12 * (growth - 1) / annual_rate


def _round_weights(weights: dict[str, float]) -> dict[str, float]:
    return {k: round(v, 4) for k, v in weights.items() if v > 0.0005}


def build_allocation_plan(db: Session, household_id, *, as_of: date | None = None) -> dict:
    today = as_of or today_utc()
    profile = derived_profile(db, household_id, as_of=today)

    if profile["age"] is None:
        raise AnalyticsError(
            "Add a birth year to the household profile before building an allocation plan. "
            "The plan needs an age to set the investing horizon."
        )
    if profile["monthly_income"] <= 0:
        raise AnalyticsError(
            "No income is recorded and no annual income override is set. Add either one so "
            "the plan can size contributions."
        )
    if profile["monthly_essential"] <= 0:
        raise AnalyticsError(
            "No essential spending could be measured. Add an essential monthly override or "
            "categorize some transactions as essential."
        )

    essential = profile["monthly_essential"]
    buffer_months = profile["checking_buffer_months"]
    emergency_months = profile["target_emergency_months"]

    checking_target = essential * buffer_months
    savings_target = essential * emergency_months
    checking_gap = max(checking_target - profile["checking_balance"], 0.0)
    savings_gap = max(savings_target - profile["savings_balance"], 0.0)
    cash_surplus = max(
        profile["checking_balance"] + profile["savings_balance"] - checking_target - savings_target,
        0.0,
    )
    months_covered = safe_div(profile["total_cash"], essential) if essential else None

    surplus = profile["monthly_surplus"]
    warnings: list[str] = []
    if profile["data_months_observed"] < 6:
        warnings.append(
            f"Only {profile['data_months_observed']} complete months of transactions are "
            "available; income and spending averages are fragile."
        )
    if surplus <= 0:
        warnings.append(
            "Measured monthly cash flow is zero or negative, so the plan has no new money "
            "to allocate. Reducing spending is the first lever."
        )
    if profile["checking_balance"] < checking_target:
        warnings.append(
            f"Checking is ${checking_gap:,.0f} below the {buffer_months:g}-month bill buffer."
        )
    if profile["savings_balance"] < savings_target:
        warnings.append(
            f"Savings is ${savings_gap:,.0f} below the {emergency_months:g}-month emergency "
            f"fund target (${savings_target:,.0f})."
        )
    if profile["sources"]["income"] == "measured":
        warnings.append(
            "Income is measured from transactions over the last 12 complete months, not "
            "entered directly; irregular income can distort the contribution plan."
        )

    # ---- Risk assumption and account allocation -----------------------------
    years_to_retirement = int(profile["years_to_retirement"] or 0)
    vol = _target_volatility(years_to_retirement, profile["risk_tolerance"], profile["dependents"])
    recommendation = market.best_portfolio_for_volatility(vol["target_volatility"])
    recommended_weights = _round_weights(recommendation["weights"])
    rolling = market.rolling_return_percentiles(recommended_weights, window=10)

    # The historical model is a projection input only. Expose its return/risk
    # statistics, not its stock/bond weights: the household plan is expressed by
    # account type, so showing the optimizer's sleeves would read as security
    # advice the app is not giving.
    risk = {
        **vol,
        "expected_return": round(recommendation["expected_return"], 4),
        "volatility": round(recommendation["volatility"], 4),
        "cagr": round(recommendation["cagr"], 4),
        "worst_year": round(recommendation["worst_year"], 4),
        "max_drawdown": round(recommendation["max_drawdown"], 4),
    }
    target_allocation = _account_allocation(
        profile, checking_target, savings_target, cash_surplus
    )
    retirement_now = next(
        row["current"] for row in target_allocation["buckets"] if row["key"] == "retirement"
    )
    if retirement_now <= 0:
        warnings.append(
            "No retirement accounts are recorded, so this target holds retirement at $0; "
            "add a retirement account to include it."
        )
    included, excluded = scope_accounts(
        db, household_id, account_types=_PLAN_ACCOUNT_TYPES
    )
    # ---- Goal funding waterfall ---------------------------------------------
    goal_progress = calculate_goal_progress(db, household_id, as_of=today)
    goals = list(goal_progress["metrics"].get("goals", []))

    dated_goals = sorted(
        [g for g in goals if g.get("state") not in ("reached", "cancelled", "archived")],
        key=lambda g: (g.get("target_date") is None, g.get("target_date") or "9999-12-31"),
    )

    # A goal linked to the account that funds the emergency floor is the same
    # money. The policy fill already counts toward it, so only the excess over
    # that contribution is funded here; otherwise the plan would reserve the
    # gap twice.
    cash_account_ids = {
        row["id"] for section in ("checking", "savings") for row in profile["accounts"][section]
    }

    ef_monthly = (
        min(surplus, savings_gap / _EF_FILL_MONTHS) if savings_gap > 0 and surplus > 0 else 0.0
    )
    remaining = max(surplus - ef_monthly, 0.0)
    goal_rows = []
    for goal in dated_goals:
        required = float(goal.get("required_monthly") or 0.0)
        if goal.get("account_id") in cash_account_ids:
            required = max(required - ef_monthly, 0.0)
        funded = min(required, remaining) if required > 0 else 0.0
        remaining = max(remaining - funded, 0.0)
        goal_rows.append(
            {
                "goal_id": goal.get("goal_id"),
                "name": goal.get("name"),
                "state": goal.get("state"),
                "target_date": goal.get("target_date"),
                "remaining_amount": goal.get("remaining_amount"),
                "required_monthly": goal.get("required_monthly"),
                "funded_monthly": money(funded),
                "shortfall_monthly": money(max(required - funded, 0.0)) if required else None,
                "note": (
                    "Link an account and set a target date to give this goal a monthly requirement."
                    if required <= 0
                    else None
                ),
            }
        )
    monthly_investing = remaining

    waterfall = [
        {
            "step": "Emergency fund",
            "monthly": money(ef_monthly),
            "detail": (
                f"Close the ${savings_gap:,.0f} savings gap over {_EF_FILL_MONTHS} months."
                if savings_gap > 0
                else "Emergency fund is already at target."
            ),
        },
        {
            "step": "Dated goals",
            "monthly": money(sum(float(r["funded_monthly"]) for r in goal_rows)),
            "detail": "Funded in deadline order until the surplus is used.",
        },
        {
            "step": "Long-term investing",
            "monthly": money(monthly_investing),
            "detail": (
                "Everything left after the cash floor and dated goals. It is not split "
                "between the taxable index and retirement here because contribution "
                "limits and payroll deferrals are not recorded."
            ),
        },
    ]

    # ---- Projection ----------------------------------------------------------
    horizon = max(years_to_retirement, 1)
    annual_contribution = monthly_investing * 12
    initial = profile["invested_balance"] + cash_surplus
    deterministic = _future_value(initial, monthly_investing, horizon, recommendation["cagr"])
    projection_10y = _future_value(
        initial, monthly_investing, min(10, horizon), recommendation["cagr"]
    )
    bootstrap = market.bootstrap_terminal_wealth(
        recommended_weights,
        initial=initial,
        annual_contribution=annual_contribution,
        years=horizon,
        paths=_BOOTSTRAP_PATHS,
    )
    need = None
    if dated_goals:
        need = sum(float(g.get("remaining_amount") or 0) for g in dated_goals)

    return AnalyticResult(
        name="build_allocation_plan",
        inputs={
            "as_of": today.isoformat(),
            "age": profile["age"],
            "years_to_retirement": years_to_retirement,
            "risk_tolerance": profile["risk_tolerance"],
            "dependents": profile["dependents"],
            "monthly_income": profile["monthly_income"],
            "monthly_essential": essential,
        },
        date_range={"start": None, "end": today.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "profile": profile,
            "cash": {
                "checking_target": money(checking_target),
                "checking_balance": money(profile["checking_balance"]),
                "checking_gap": money(checking_gap),
                "savings_target": money(savings_target),
                "savings_balance": money(profile["savings_balance"]),
                "savings_gap": money(savings_gap),
                "emergency_months": emergency_months,
                "months_covered": money(months_covered, 2) if months_covered is not None else None,
                "cash_surplus_above_targets": money(cash_surplus),
                "deployable_now": money(cash_surplus),
            },
            "risk": risk,
            "target_allocation": target_allocation,
            "goals": goal_rows,
            "waterfall": waterfall,
            "monthly_surplus": money(surplus),
            "monthly_ef_contribution": money(ef_monthly),
            "monthly_investing": money(monthly_investing),
            "projection": {
                "horizon_years": horizon,
                "initial": money(initial),
                "monthly_contribution": money(monthly_investing),
                "annual_contribution": money(annual_contribution),
                "deterministic_real_at_horizon": money(deterministic),
                "deterministic_real_at_10y": money(projection_10y),
                "bootstrap_real": bootstrap,
                "goal_need_at_horizon": money(need) if need is not None else None,
                "goal_coverage_ratio": (
                    money(safe_div(bootstrap["p50"], need), 2) if need else None
                ),
            },
            "rolling_10y_real": rolling,
            "warnings": warnings,
        },
        caveats=[
            "Historical returns are US-only, annual, and backward-looking; they do not "
            "predict your future returns. The bootstrap resamples 1928–2025 in 5-year blocks.",
            "The projection uses arithmetic real mean returns for frontier math and "
            "geometric real CAGR for compounding; both are labelled in the payload. The "
            "stock/bond weights behind that assumption are not a recommendation.",
            "The target allocation is by account type, not by security. It does not model "
            "taxes, fees, contribution limits, or the investments held inside retirement "
            "accounts.",
            "Checking and savings targets are policy inputs (buffer months, emergency "
            "months), not historical optima. Cash above both targets is assigned to the "
            "taxable index bucket instead of being left unallocated.",
            "A goal linked to the checking or savings account counts toward the emergency "
            "floor, so only the part above the policy contribution is funded here.",
            "The plan assumes contributions continue monthly; it does not model "
            "sequence-of-returns risk at retirement.",
            *goal_progress["caveats"][:2],
        ],
        methodology=(
            "Cash targets = essential monthly spend × buffer/emergency months from the "
            "household profile. The account target puts those dollar targets in checking "
            "and high-yield savings, keeps retirement and HSA balances in their existing "
            "accounts, and assigns the brokerage balance plus cash above both targets to "
            "the taxable S&P 500 bucket. Target volatility = 18% × horizon factor (1.0 at "
            "25+ years, 0.85 at 15+, 0.70 at 10+, 0.50 at 5+, 0.30 below) × risk tolerance "
            "multiplier (0.70/1.00/1.20) − 1pp per dependent (max 5), floored at 5%. That "
            "volatility budget selects the historical return assumption used by the "
            "projection; its stock/bond weights are not shown as advice. The monthly "
            "surplus funds the emergency-fund gap over 12 months, then dated goals by "
            "deadline, then investing. Projections compound the geometric real CAGR and "
            "are cross-checked by a 2,000-path 5-year block bootstrap."
        ),
    ).as_dict()
