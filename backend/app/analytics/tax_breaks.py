"""Federal tax-break opportunities, matched from the household's own ledger.

The catalog is a vendored copy of everytaxbreak.com's 2026 Markdown list (CC BY
4.0). The runtime never downloads it: ``load_tax_break_catalog`` reads the
committed file, and ``identify_tax_break_opportunities`` pairs catalog entries
with facts Pecunia already stores (profile, balances, spending categories,
investment transactions) to say which breaks are worth checking and why.

This is deliberately deterministic. The LLM layer only narrates the result; it
does not decide eligibility. Every match carries the evidence that triggered it
and a confidence tier:

``high``
    Directly supported by recorded data (a mortgage balance, a dependent, a
    retirement account). Still subject to the legal conditions on the rule.
``medium``
    Likely relevant, but depends on a fact the ledger cannot verify (plan
    availability, filing status, whether spending was really deductible).
``review``
    A provision worth knowing about; Pecunia has no data that can confirm it.

The catalog's "up to $X" values are top-bracket illustrations, not savings this
household would receive. They are never summed into a single promise.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    AnalyticsError,
    account_dict,
    latest_snapshot_for_accounts,
    scope_accounts,
    today_utc,
)
from app.analytics.spending import spending_by_category
from app.logging_conf import get_logger
from app.models.accounts import FinancialAccount
from app.models.investments import InvestmentTransaction
from app.models.planning import TaxBreakDismissal
from app.models.properties import Property
from app.models.transactions import Category, Transaction
from app.services.household_profile import derived_profile

log = get_logger("pecunia.analytics.tax_breaks")

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "tax_breaks.md"
CATALOG_SOURCE_URL = "https://everytaxbreak.com/breaks.md"
CATALOG_HOME_URL = "https://everytaxbreak.com"
CATALOG_LICENSE = "CC BY 4.0"
TREATMENT = "Federal only. Information, not tax advice."

_ITEM_RE = re.compile(r"^- \*\*(?P<title>.+?)\*\* \((?P<irc>.*?)\): (?P<body>.+)$")
_URL_RE = re.compile(r"(?P<url>https://\S+)\s*$")
_DEADLINE_RE = re.compile(r"Deadline: (?P<deadline>.+?)\.\s*$")
_SECTION_RE = re.compile(r"^## (?P<section>.+?)\s*$")
_TITLE_RE = re.compile(r"^# (?P<title>.+?)\s*$")
_UPDATED_RE = re.compile(r"updated (?P<date>\d{4}-\d{2}-\d{2})")
_MAX_SAVINGS_RE = re.compile(r"Up to \$([\d,]+)")

TIER_ORDER = {"high": 0, "medium": 1, "review": 2}
TIER_LABELS = {
    "high": "Strong matches",
    "medium": "Worth checking",
    "review": "Needs facts only you know",
}


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CatalogItem:
    slug: str
    title: str
    irc: str
    summary: str
    deadline: str | None
    url: str
    section: str
    max_savings: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.slug,
            "title": self.title,
            "irc": self.irc,
            "summary": self.summary,
            "deadline": self.deadline,
            "url": self.url,
            "section": self.section,
            "catalog_max_savings": self.max_savings,
        }


@dataclass(frozen=True)
class TaxBreakCatalog:
    title: str
    updated: str | None
    year: int | None
    items: dict[str, CatalogItem]
    sections: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "updated": self.updated,
            "count": len(self.items),
            "sections": list(self.sections),
            "source_url": CATALOG_SOURCE_URL,
            "license": CATALOG_LICENSE,
            "attribution": "Every federal tax break, everytaxbreak.com (CC BY 4.0)",
        }


def parse_tax_break_catalog(text: str) -> TaxBreakCatalog:
    """Parse the Markdown list into a slug-keyed catalog.

    Raises ``ValueError`` when the file does not look like the expected list,
    rather than silently returning a partial catalog.
    """
    title = "Every federal tax break"
    updated: str | None = None
    year: int | None = None
    section = "Other"
    sections: list[str] = []
    items: dict[str, CatalogItem] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if m := _TITLE_RE.match(line):
            title = m.group("title")
            if y := re.search(r"\b(20\d{2})\b", title):
                year = int(y.group(1))
            continue
        if m := _UPDATED_RE.search(line):
            updated = m.group("date")
            continue
        if m := _SECTION_RE.match(line):
            section = m.group("section")
            if section not in sections:
                sections.append(section)
            continue
        if not line.startswith("- **"):
            continue
        m = _ITEM_RE.match(line)
        if not m:
            continue
        body = m.group("body")
        url_match = _URL_RE.search(body)
        if not url_match:
            continue
        url = url_match.group("url")
        body = body[: url_match.start()].strip()
        deadline = None
        if dm := _DEADLINE_RE.search(body):
            deadline = dm.group("deadline").strip()
            body = body[: dm.start()].strip()
        # Italicised disclaimers occasionally follow the summary sentence.
        body = re.sub(r"\s*\*\([^)]*\)\*$", "", body).strip()
        if not body.endswith((".", "!", "?")):
            body = f"{body}."
        slug = url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".md")
        max_savings = None
        # The catalog sometimes says "Up to $24,500 of pay ... Up to $9,065 a year": the
        # last "Up to" amount is the tax saving, the earlier one is the contribution.
        savings = _MAX_SAVINGS_RE.findall(m.group("body"))
        if savings:
            max_savings = int(savings[-1].replace(",", ""))
        items[slug] = CatalogItem(
            slug=slug,
            title=m.group("title"),
            irc=m.group("irc"),
            summary=body,
            deadline=deadline,
            url=url,
            section=section,
            max_savings=max_savings,
        )

    if len(items) < 100:
        raise ValueError(
            f"tax-break catalog parsed only {len(items)} entries; expected the full list"
        )
    return TaxBreakCatalog(
        title=title,
        updated=updated,
        year=year,
        items=items,
        sections=tuple(sections),
    )


@lru_cache(maxsize=1)
def load_tax_break_catalog() -> TaxBreakCatalog:
    return parse_tax_break_catalog(CATALOG_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Household facts
# ---------------------------------------------------------------------------


@dataclass
class SpendTag:
    amount: float = 0.0
    categories: set[str] = field(default_factory=set)

    def as_dict(self) -> dict[str, Any]:
        return {
            "annual_amount": round(self.amount, 2),
            "categories": sorted(self.categories),
        }


_TAG_PATTERNS: dict[str, re.Pattern[str]] = {
    "charitable": re.compile(
        r"charit|donat|tithe|nonprofit|non-profit|church|fundrais|^giving$", re.I
    ),
    "medical": re.compile(
        r"medical|dental|vision|doctor|hospital|pharmac|therapy|clinic|"
        r"health ?(care|insurance)|insurance.*(health|medical)",
        re.I,
    ),
    "childcare": re.compile(
        r"child ?care|day ?care|preschool|after ?school|nanny|babysit|child care", re.I
    ),
    "education": re.compile(
        r"education|tuition|college|university|school|course fee|textbook",
        re.I,
    ),
    "home_improvement": re.compile(
        r"home improvement|renovation|remodel|contractor|roofing|hvac|plumbing|"
        r"electrical|lumber|hardware",
        re.I,
    ),
    "rent": re.compile(r"^rent$|rent payment|rent &|housing", re.I),
    "utilities": re.compile(r"utilit|electric|gas bill|water bill|sewer|trash", re.I),
    "phone_internet": re.compile(r"phone|mobile|wireless|internet|telecom|cable", re.I),
    "dining": re.compile(r"dining|restaurant|coffee|fast food|food & drink", re.I),
    "travel": re.compile(r"travel|airfare|airline|hotel|lodging|vacation", re.I),
    "commuting": re.compile(r"transit|parking|commut|rideshare|uber|lyft|fuel|gasoline", re.I),
    "home_insurance": re.compile(r"home.*insurance|homeowner.*insurance|hazard insurance", re.I),
}

_INCOME_PATTERNS: dict[str, re.Pattern[str]] = {
    "self_employment": re.compile(
        r"business|self[- ]?employ|freelanc|consult|1099|contract|sole prop|schedule c|"
        r"side hustle|gig",
        re.I,
    ),
    "rental": re.compile(r"rental|rent received|lease income|rent income", re.I),
    "interest": re.compile(r"interest", re.I),
    "dividend": re.compile(r"dividend", re.I),
}


@dataclass
class TaxFacts:
    as_of: date
    tax_year: int
    window_start: date
    window_end: date
    annual_income: float
    income_source: str
    monthly_income: float
    monthly_expenses: float
    dependents: int
    max_age: int | None
    primary_age: int | None
    partner_age: int | None
    partner_present: bool
    retired: bool
    retirement_age: int
    checking_balance: float
    savings_balance: float
    brokerage_balance: float
    retirement_balance: float
    hsa_balance: float
    mortgage_balance: float
    loan_balance: float
    student_loan_balance: float
    auto_loan_balance: float
    credit_card_balance: float
    property_count: int
    property_value: float
    dividend_income_ytd: float
    interest_income_ytd: float
    retirement_contributions_ytd: float
    hsa_contributions_ytd: float
    self_employment_income: float
    rental_income: float
    spending_tags: dict[str, SpendTag]
    account_types: dict[str, int]

    def spend(self, tag: str) -> float:
        row = self.spending_tags.get(tag)
        return row.amount if row else 0.0

    def tag_categories(self, tag: str) -> list[str]:
        row = self.spending_tags.get(tag)
        return sorted(row.categories) if row else []

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "tax_year": self.tax_year,
            "window": {"start": self.window_start.isoformat(), "end": self.window_end.isoformat()},
            "annual_income": round(self.annual_income, 2),
            "income_source": self.income_source,
            "monthly_expenses": round(self.monthly_expenses, 2),
            "dependents": self.dependents,
            "max_age": self.max_age,
            "primary_age": self.primary_age,
            "partner_age": self.partner_age,
            "partner_present": self.partner_present,
            "retired": self.retired,
            "retirement_age": self.retirement_age,
            "balances": {
                "checking": round(self.checking_balance, 2),
                "savings": round(self.savings_balance, 2),
                "brokerage": round(self.brokerage_balance, 2),
                "retirement": round(self.retirement_balance, 2),
                "hsa": round(self.hsa_balance, 2),
                "mortgage": round(self.mortgage_balance, 2),
                "loans": round(self.loan_balance, 2),
                "student_loans": round(self.student_loan_balance, 2),
                "auto_loans": round(self.auto_loan_balance, 2),
                "credit_cards": round(self.credit_card_balance, 2),
            },
            "properties": {
                "count": self.property_count,
                "market_value": round(self.property_value, 2),
            },
            "tax_year_to_date": {
                "dividend_income": round(self.dividend_income_ytd, 2),
                "interest_income": round(self.interest_income_ytd, 2),
                "retirement_contributions": round(self.retirement_contributions_ytd, 2),
                "hsa_contributions": round(self.hsa_contributions_ytd, 2),
            },
            "income_by_kind": {
                "self_employment": round(self.self_employment_income, 2),
                "rental": round(self.rental_income, 2),
            },
            "spending_tags": {
                tag: row.as_dict() for tag, row in sorted(self.spending_tags.items())
            },
            "account_types": dict(sorted(self.account_types.items())),
        }


def _account_balances(
    db: Session, household_id, as_of: date
) -> tuple[dict[str, float], dict[str, int], list[FinancialAccount], list[Any]]:
    included, excluded = scope_accounts(db, household_id)
    snapshots = latest_snapshot_for_accounts(db, [a.id for a in included], as_of)
    balances: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for account in included:
        balance = snapshots.get(str(account.id))
        if balance is None:
            balance = float(account.current_balance or 0.0)
        balances[account.type] += abs(balance)
        counts[account.type] += 1
    return dict(balances), dict(counts), included, excluded


def _income_by_kind(
    db: Session, household_id, start: date, end: date, account_ids: Iterable
) -> dict[str, float]:
    rows = db.execute(
        select(Category.name, func.sum(Transaction.amount))
        .join(Category, Transaction.category_id == Category.id)
        .where(
            Transaction.household_id == household_id,
            Transaction.account_id.in_(list(account_ids)),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.amount > 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Category.kind == "income",
            Category.exclude_from_reports.is_(False),
        )
        .group_by(Category.name)
    ).all()
    totals: dict[str, float] = defaultdict(float)
    for name, total in rows:
        for kind, pattern in _INCOME_PATTERNS.items():
            if pattern.search(name or ""):
                totals[kind] += float(total or 0.0)
    return dict(totals)


def _investment_flows(
    db: Session, household_id, start: date, end: date, account_ids: Iterable
) -> dict[tuple[str, str], float]:
    rows = db.execute(
        select(
            FinancialAccount.type,
            InvestmentTransaction.type,
            func.sum(func.abs(InvestmentTransaction.amount)),
        )
        .join(FinancialAccount, InvestmentTransaction.account_id == FinancialAccount.id)
        .where(
            InvestmentTransaction.household_id == household_id,
            InvestmentTransaction.account_id.in_(list(account_ids)),
            InvestmentTransaction.trade_date >= start,
            InvestmentTransaction.trade_date <= end,
        )
        .group_by(FinancialAccount.type, InvestmentTransaction.type)
    ).all()
    return {
        (str(account_type), str(kind)): float(total or 0.0) for account_type, kind, total in rows
    }


def build_tax_facts(
    db: Session,
    household_id,
    *,
    tax_year: int,
    as_of: date | None = None,
) -> TaxFacts:
    if not 2000 <= tax_year <= 2100:
        raise AnalyticsError("tax year must be between 2000 and 2100")
    as_of = as_of or today_utc()
    profile = derived_profile(db, household_id, as_of=as_of)
    tax_start = date(tax_year, 1, 1)
    tax_end = date(tax_year, 12, 31)
    window_start = tax_start
    window_end = min(as_of, tax_end)
    balances, counts, included, _excluded = _account_balances(db, household_id, as_of)
    account_ids = [a.id for a in included]
    investment_ids = [a.id for a in included if a.type in {"brokerage", "retirement", "hsa"}]

    spending = spending_by_category(db, household_id, start_date=window_start, end_date=window_end)
    tags: dict[str, SpendTag] = {}
    for row in spending["metrics"].get("categories", []):
        name = row.get("category_name") or "Uncategorized"
        for tag, pattern in _TAG_PATTERNS.items():
            if pattern.search(name):
                entry = tags.setdefault(tag, SpendTag())
                entry.amount += float(row.get("total") or 0.0)
                entry.categories.add(name)

    income_kinds = _income_by_kind(db, household_id, window_start, window_end, account_ids)
    flows = _investment_flows(db, household_id, tax_start, window_end, investment_ids)

    properties = db.scalars(select(Property).where(Property.household_id == household_id)).all()
    property_value = sum(float(p.market_value or 0.0) for p in properties)

    primary_age = profile.get("primary_age")
    partner_age = profile.get("partner_age")
    ages = [a for a in (primary_age, partner_age) if a is not None]
    max_age = max(ages) if ages else None
    retirement_age = int(profile.get("retirement_age") or 65)

    student_loan = 0.0
    auto_loan = 0.0
    for loan in included:
        if loan.type != "loan":
            continue
        label = f"{loan.name} {loan.subtype or ''}".lower()
        if "student" in label:
            student_loan += abs(float(loan.current_balance or 0.0))
        elif re.search(r"auto|car|vehicle", label):
            auto_loan += abs(float(loan.current_balance or 0.0))

    annual_income = float(profile.get("annual_income") or 0.0)
    # Dividends and interest inside a retirement account or HSA are not taxable
    # in the year received; counting them would trigger taxable-account rules.
    taxable_types = {"brokerage", "checking", "savings"}
    dividend_income = sum(
        total
        for (kind, txn_type), total in flows.items()
        if txn_type == "dividend" and kind in taxable_types
    )
    interest_income = sum(
        total
        for (kind, txn_type), total in flows.items()
        if txn_type == "interest" and kind in taxable_types
    )
    # Imports record some contributions as transfer_in; both are inflows to the plan.
    retirement_contributions = flows.get(("retirement", "contribution"), 0.0) + flows.get(
        ("retirement", "transfer_in"), 0.0
    )
    hsa_contributions = flows.get(("hsa", "contribution"), 0.0) + flows.get(
        ("hsa", "transfer_in"), 0.0
    )

    return TaxFacts(
        as_of=as_of,
        tax_year=tax_year,
        window_start=window_start,
        window_end=window_end,
        annual_income=annual_income,
        income_source=str(profile.get("sources", {}).get("income", "measured")),
        monthly_income=float(profile.get("monthly_income") or 0.0),
        monthly_expenses=float(profile.get("monthly_expenses") or 0.0),
        dependents=int(profile.get("dependents") or 0),
        max_age=max_age,
        primary_age=primary_age,
        partner_age=partner_age,
        partner_present=partner_age is not None,
        retired=max_age is not None and max_age >= retirement_age,
        retirement_age=retirement_age,
        checking_balance=balances.get("checking", 0.0),
        savings_balance=sum(
            balances.get(t, 0.0) for t in ("savings", "money_market", "certificate_of_deposit")
        ),
        brokerage_balance=balances.get("brokerage", 0.0),
        retirement_balance=balances.get("retirement", 0.0),
        hsa_balance=balances.get("hsa", 0.0),
        mortgage_balance=balances.get("mortgage", 0.0),
        loan_balance=balances.get("loan", 0.0),
        student_loan_balance=student_loan,
        auto_loan_balance=auto_loan,
        credit_card_balance=balances.get("credit_card", 0.0),
        property_count=len(properties),
        property_value=property_value,
        dividend_income_ytd=dividend_income,
        interest_income_ytd=interest_income,
        retirement_contributions_ytd=retirement_contributions,
        hsa_contributions_ytd=hsa_contributions,
        self_employment_income=income_kinds.get("self_employment", 0.0),
        rental_income=income_kinds.get("rental", 0.0),
        spending_tags=tags,
        account_types=counts,
    )


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    tier: str
    why: list[str]


RuleFn = Callable[[TaxFacts], Match | None]


@dataclass(frozen=True)
class Rule:
    slug: str
    fn: RuleFn


RULES: list[Rule] = []


def rule(slug: str) -> Callable[[RuleFn], RuleFn]:
    def register(fn: RuleFn) -> RuleFn:
        RULES.append(Rule(slug=slug, fn=fn))
        return fn

    return register


def usd(value: float) -> str:
    return f"${value:,.0f}"


def _hit(tier: str, *why: str) -> Match:
    return Match(tier=tier, why=[line for line in why if line])


def _income_line(f: TaxFacts) -> str:
    source = "profile override" if f.income_source == "profile" else "measured, annualized"
    return f"Income is {usd(f.annual_income)} ({source})."


@rule("itemize-or-take-the-standard-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    evidence = []
    if f.mortgage_balance:
        evidence.append(f"a {usd(f.mortgage_balance)} mortgage")
    if f.spend("charitable"):
        evidence.append(f"{usd(f.spend('charitable'))} of charitable giving")
    if f.property_count:
        evidence.append(f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'}")
    if evidence:
        return _hit(
            "medium",
            f"You have {', '.join(evidence)}, which can feed an itemized return.",
            "The standard deduction may still be larger; the ledger does not record enough to "
            "compare the two.",
        )
    return _hit(
        "review", _income_line(f), "Compare the standard deduction with your actual deductions."
    )


@rule("estimated-tax-safe-harbor")
def _(f: TaxFacts) -> Match | None:
    variable = (
        f.self_employment_income + f.rental_income + f.dividend_income_ytd + f.interest_income_ytd
    )
    if variable < 1_000:
        return None
    return _hit(
        "medium",
        f"Non-wage income of {usd(variable)} is recorded this tax year.",
        "Self-employment or investment income can require quarterly payments; the safe harbor is "
        "90% of this year's tax or 100-110% of last year's.",
    )


@rule("know-what-your-next-dollar-costs")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    return _hit(
        "medium",
        _income_line(f),
        "Knowing the marginal bracket tells you what a deductible dollar is actually worth.",
    )


@rule("owe-under-1000-and-theres-no-penalty")
def _(f: TaxFacts) -> Match | None:
    variable = (
        f.self_employment_income + f.rental_income + f.dividend_income_ytd + f.interest_income_ytd
    )
    if variable < 1_000:
        return None
    return _hit(
        "review",
        f"Non-wage income of {usd(variable)} is recorded this tax year.",
        "Withholding and payments need to cover the tax; staying under the $1,000 balance due "
        "avoids the underpayment penalty.",
    )


@rule("card-rewards-and-miles-arent-income")
def _(f: TaxFacts) -> Match | None:
    if f.credit_card_balance <= 0:
        return None
    return _hit(
        "review",
        f"A credit-card balance of {usd(f.credit_card_balance)} is recorded.",
        "Rewards and miles from personal spending are generally not taxable income.",
    )


@rule("deduct-sales-tax-instead-of-state-income-tax")
def _(f: TaxFacts) -> Match | None:
    if f.property_count <= 0 and f.mortgage_balance <= 0:
        return None
    evidence = []
    if f.property_count:
        evidence.append(f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'}")
    if f.mortgage_balance:
        evidence.append(f"a {usd(f.mortgage_balance)} mortgage")
    return _hit(
        "review",
        f"{' and '.join(evidence)} recorded; state and local tax paid is not recorded.",
        "In a no-income-tax state, the sales-tax deduction can beat deducting state income tax.",
    )


@rule("401k-contribution-limit")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    if f.retirement_balance > 0:
        why = [f"A retirement account with {usd(f.retirement_balance)} is recorded."]
        if f.retirement_contributions_ytd > 0:
            why.insert(
                0,
                f"{usd(f.retirement_contributions_ytd)} of contributions appear this tax year.",
            )
        return _hit(
            "medium" if f.retirement_contributions_ytd <= 0 else "high",
            *why,
            "The 2026 employee limit is $24,500, and the deadline is the last paycheck of the year.",
        )
    return _hit(
        "medium",
        _income_line(f),
        "No retirement account is recorded; if an employer plan is available, contributions are "
        "the simplest pre-tax break.",
    )


@rule("401k-catch-up-contributions")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 50:
        return None
    return _hit(
        "high",
        f"The oldest adult on the profile is {f.max_age}, past the 50-year catch-up threshold.",
        "The 2026 catch-up is $8,000 on top of the employee limit.",
    )


@rule("401k-super-catch-up")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or not 60 <= f.max_age <= 63:
        return None
    return _hit(
        "high",
        f"Age {f.max_age} falls in the 60-63 window.",
        "The 2026 super catch-up replaces the $8,000 catch-up with $11,250.",
    )


@rule("roth-vs-traditional-401k")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    return _hit(
        "medium",
        _income_line(f),
        "Traditional skips tax at today's rate; Roth skips it at the rate you expect in retirement.",
    )


@rule("mega-backdoor-roth")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income < 200_000 or f.retirement_balance <= 0:
        return None
    return _hit(
        "medium",
        _income_line(f),
        f"A {usd(f.retirement_balance)} retirement balance is recorded.",
        "This needs an after-tax 401(k) feature and in-plan conversion; most plans do not offer it.",
    )


@rule("hsa-payroll-contributions")
def _(f: TaxFacts) -> Match | None:
    if f.hsa_balance <= 0:
        return None
    return _hit(
        "high",
        f"An HSA with {usd(f.hsa_balance)} is recorded.",
        "Payroll contributions skip income tax plus Medicare and Social Security; 2026 limits are "
        "$4,400 alone and $8,750 for a family.",
    )


@rule("hsa")
def _(f: TaxFacts) -> Match | None:
    if f.hsa_balance > 0 or f.spend("medical") <= 1_000:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('medical'))} of medical spending is recorded and no HSA balance appears.",
        "An HSA requires a high-deductible health plan; check that first.",
    )


@rule("hsa-catch-up")
def _(f: TaxFacts) -> Match | None:
    if f.hsa_balance <= 0 or f.max_age is None or f.max_age < 55:
        return None
    return _hit(
        "high",
        f"An HSA is recorded and the oldest adult is {f.max_age}.",
        "The extra HSA catch-up starts at 55.",
    )


@rule("hsa-receipts")
def _(f: TaxFacts) -> Match | None:
    if f.hsa_balance <= 0:
        return None
    return _hit(
        "high",
        f"An HSA with {usd(f.hsa_balance)} is recorded.",
        "Keeping receipts lets you reimburse qualified expenses tax-free years later.",
    )


@rule("dependent-care-fsa")
def _(f: TaxFacts) -> Match | None:
    if f.spend("childcare") > 0:
        return _hit(
            "high",
            f"{usd(f.spend('childcare'))} of childcare spending is recorded in "
            f"{', '.join(f.tag_categories('childcare')) or 'the ledger'}.",
            "The 2026 household limit is $7,500 and the choice is made at open enrollment.",
        )
    if f.dependents > 0:
        return _hit(
            "medium",
            f"{f.dependents} dependent(s) are recorded, but no childcare spending is categorized.",
            "The 2026 household limit is $7,500 if you pay for care for a child under 13.",
        )
    return None


@rule("health-fsa")
def _(f: TaxFacts) -> Match | None:
    if f.hsa_balance > 0 or f.spend("medical") <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('medical'))} of medical spending is recorded and no HSA is present.",
        "A health FSA is chosen at open enrollment and is use-it-or-lose-it apart from a small carryover.",
    )


@rule("commuter-benefits")
def _(f: TaxFacts) -> Match | None:
    if f.spend("commuting") <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('commuting'))} of commuting spending is recorded.",
        "Payroll transit and parking benefits are pre-tax if the employer offers them.",
    )


@rule("educational-assistance")
def _(f: TaxFacts) -> Match | None:
    if f.spend("education") <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('education'))} of education spending is recorded.",
        "An employer can pay up to $5,250 a year of tuition or student loans tax-free.",
    )


@rule("w-4-withholding")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    return _hit(
        "medium",
        _income_line(f),
        "A large refund is an interest-free loan to the IRS; tune the W-4 instead.",
    )


@rule("tax-loss-harvesting")
def _(f: TaxFacts) -> Match | None:
    if f.brokerage_balance <= 0:
        return None
    return _hit(
        "medium",
        f"A taxable brokerage balance of {usd(f.brokerage_balance)} is recorded.",
        "Realizing losses can offset gains and up to $3,000 of ordinary income per year.",
    )


@rule("long-term-capital-gains")
def _(f: TaxFacts) -> Match | None:
    if f.brokerage_balance <= 0:
        return None
    return _hit(
        "medium",
        f"A taxable brokerage balance of {usd(f.brokerage_balance)} is recorded.",
        "Holding for more than a year usually moves gains from ordinary rates to long-term rates.",
    )


@rule("specific-lot-identification")
def _(f: TaxFacts) -> Match | None:
    if f.brokerage_balance <= 0:
        return None
    return _hit(
        "medium",
        f"A taxable brokerage balance of {usd(f.brokerage_balance)} is recorded.",
        "Choosing which lots to sell controls whether the gain is long-term and how large it is.",
    )


@rule("wash-sale-rule")
def _(f: TaxFacts) -> Match | None:
    if f.brokerage_balance <= 0:
        return None
    return _hit(
        "review",
        f"A taxable brokerage balance of {usd(f.brokerage_balance)} is recorded.",
        "Buying the same or a substantially identical security within 30 days cancels the loss.",
    )


@rule("0-percent-capital-gains")
def _(f: TaxFacts) -> Match | None:
    if f.brokerage_balance <= 0 or f.annual_income > 100_000:
        return None
    return _hit(
        "high",
        f"Measured income is {usd(f.annual_income)} and a taxable brokerage is recorded.",
        "At that income level the 0% long-term capital-gains bracket may apply; confirm with the "
        "taxable-income figure, not gross income.",
    )


@rule("treasury-interest-state-tax")
def _(f: TaxFacts) -> Match | None:
    if f.savings_balance <= 0 and f.brokerage_balance <= 0:
        return None
    return _hit(
        "review",
        f"Cash savings of {usd(f.savings_balance)} and a brokerage balance of "
        f"{usd(f.brokerage_balance)} are recorded.",
        "Treasury interest is exempt from state income tax; bank interest is not.",
    )


@rule("i-bonds")
def _(f: TaxFacts) -> Match | None:
    if f.savings_balance < 10_000:
        return None
    return _hit(
        "medium",
        f"Cash savings of {usd(f.savings_balance)} are recorded.",
        "I-bond interest is deferred and can be tax-free for education; the annual purchase cap applies.",
    )


@rule("investment-interest")
def _(f: TaxFacts) -> Match | None:
    if f.mortgage_balance <= 0 or f.brokerage_balance <= 0:
        return None
    return _hit(
        "review",
        f"Mortgage debt of {usd(f.mortgage_balance)} and a taxable brokerage of "
        f"{usd(f.brokerage_balance)} are recorded.",
        "Interest on money borrowed to invest may be deductible against investment income.",
    )


@rule("hold-61-days-for-qualified-dividends")
def _(f: TaxFacts) -> Match | None:
    if f.dividend_income_ytd <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.dividend_income_ytd)} of dividend income is recorded this tax year.",
        "The 61-day holding window decides whether the dividend is taxed at ordinary or capital-gains rates.",
    )


@rule("municipal-bonds")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income < 200_000 or f.brokerage_balance <= 0:
        return None
    return _hit(
        "review",
        _income_line(f),
        "Municipal-bond interest is federally tax-free; compare the tax-equivalent yield.",
    )


@rule("hold-etfs-not-mutual-funds-in-a-taxable-account")
def _(f: TaxFacts) -> Match | None:
    if f.brokerage_balance <= 0:
        return None
    return _hit(
        "review",
        f"A taxable brokerage balance of {usd(f.brokerage_balance)} is recorded.",
        "ETFs generally distribute fewer capital gains than mutual funds.",
    )


@rule("roth-ira")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    return _hit(
        "medium",
        _income_line(f),
        "Roth IRA contributions are after-tax but grow and come out tax-free; income limits apply.",
    )


@rule("backdoor-roth-ira")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income < 250_000:
        return None
    return _hit(
        "medium",
        _income_line(f),
        "At this income the direct Roth IRA route is likely phased out; the backdoor route needs "
        "care with existing pre-tax IRA balances.",
    )


@rule("traditional-ira-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0:
        return None
    tier = "review" if f.retirement_balance > 0 else "medium"
    return _hit(
        tier,
        _income_line(f),
        "Deductibility depends on whether you or a spouse is covered by a workplace plan.",
    )


@rule("spousal-ira")
def _(f: TaxFacts) -> Match | None:
    if not f.partner_present or f.annual_income <= 0:
        return None
    return _hit(
        "high",
        f"A partner is on the profile (age {f.partner_age}) and household income is "
        f"{usd(f.annual_income)}.",
        "A non-working or lower-earning spouse can still fund their own IRA.",
    )


@rule("roth-conversion")
def _(f: TaxFacts) -> Match | None:
    if f.retirement_balance <= 0 or not (f.retired or f.annual_income <= 100_000):
        return None
    return _hit(
        "review",
        f"A {usd(f.retirement_balance)} retirement balance is recorded and "
        f"{'you are past the retirement age on the profile' if f.retired else 'income is currently low'}.",
        "A low-income year is when a partial Roth conversion costs least; it is irreversible.",
    )


@rule("senior-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 65:
        return None
    return _hit(
        "high",
        f"The oldest adult on the profile is {f.max_age}.",
        "The extra senior deduction phases out at higher income; confirm the 2026 threshold.",
    )


@rule("larger-standard-deduction-at-65")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 65:
        return None
    return _hit(
        "high",
        f"The oldest adult on the profile is {f.max_age}.",
        "The standard deduction gets an additional amount at 65.",
    )


@rule("rule-of-55")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 55 or not f.retired:
        return None
    return _hit(
        "high",
        f"Age {f.max_age} and past the retirement age on the profile.",
        "Penalty-free 401(k) withdrawals can start at 55 after leaving the employer, not 59½.",
    )


@rule("credit-for-the-elderly-or-disabled")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 65 or f.annual_income > 30_000:
        return None
    return _hit(
        "review",
        f"Age {f.max_age} with income of {usd(f.annual_income)}.",
        "The credit is small and income-limited, but worth checking at this income level.",
    )


@rule("1000-a-year-for-an-emergency-penalty-free")
def _(f: TaxFacts) -> Match | None:
    if f.retirement_balance <= 0:
        return None
    return _hit(
        "medium",
        f"A {usd(f.retirement_balance)} retirement balance is recorded.",
        "An emergency withdrawal can avoid the 10% penalty, but the tax is still due.",
    )


@rule("medical-expense-deduction")
def _(f: TaxFacts) -> Match | None:
    medical = f.spend("medical")
    if medical <= 0:
        return None
    ratio = medical / f.annual_income if f.annual_income > 0 else 0.0
    if f.annual_income > 0 and ratio >= 0.075:
        return _hit(
            "high",
            f"{usd(medical)} of medical spending is {ratio:.1%} of measured income, above the "
            "7.5% floor.",
            "Only the excess over 7.5% of adjusted gross income counts, and you must itemize.",
        )
    # Below the 7.5% floor there is no deduction to take; listing it would be noise.
    return None


@rule("long-term-care-insurance")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 50:
        return None
    return _hit(
        "review",
        f"The oldest adult on the profile is {f.max_age}.",
        "Premiums are deductible only above the medical-expense floor and within age-based limits.",
    )


@rule("limited-purpose-fsa-beside-an-hsa")
def _(f: TaxFacts) -> Match | None:
    if f.hsa_balance <= 0:
        return None
    return _hit(
        "review",
        f"An HSA with {usd(f.hsa_balance)} is recorded.",
        "A limited-purpose FSA can cover dental and vision alongside an HSA.",
    )


@rule("child-tax-credit")
def _(f: TaxFacts) -> Match | None:
    if f.dependents <= 0:
        return None
    return _hit(
        "high",
        f"{f.dependents} dependent(s) are recorded on the profile.",
        "The credit is per qualifying child and phases out at higher income.",
    )


@rule("credit-for-other-dependents")
def _(f: TaxFacts) -> Match | None:
    if f.dependents <= 0:
        return None
    return _hit(
        "medium",
        f"{f.dependents} dependent(s) are recorded on the profile.",
        "Dependents who are not qualifying children may still attract the $500 credit.",
    )


@rule("child-and-dependent-care-credit")
def _(f: TaxFacts) -> Match | None:
    if f.spend("childcare") > 0:
        return _hit(
            "high",
            f"{usd(f.spend('childcare'))} of childcare spending is recorded.",
            "The credit covers a share of care costs for a child under 13; the FSA and the credit "
            "interact, so compare them.",
        )
    if f.dependents > 0:
        return _hit(
            "medium",
            f"{f.dependents} dependent(s) are recorded but no childcare spending is categorized.",
            "The credit requires work-related care costs.",
        )
    return None


@rule("529-plan")
def _(f: TaxFacts) -> Match | None:
    if f.spend("education") > 0:
        return _hit(
            "high",
            f"{usd(f.spend('education'))} of education spending is recorded.",
            "529 growth is tax-free for qualified education costs; some states add a deduction.",
        )
    if f.dependents > 0:
        return _hit(
            "medium",
            f"{f.dependents} dependent(s) are recorded.",
            "A 529 can be opened before the child is in school; unused funds now have more options.",
        )
    return None


@rule("529-to-roth-ira")
def _(f: TaxFacts) -> Match | None:
    if f.dependents <= 0 or f.spend("education") <= 0:
        return None
    return _hit(
        "medium",
        "Dependents and education spending are recorded.",
        "Unused 529 money can move to the beneficiary's Roth IRA within lifetime and 15-year limits.",
    )


@rule("american-opportunity-tax-credit")
def _(f: TaxFacts) -> Match | None:
    if f.spend("education") <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.spend('education'))} of education spending is recorded.",
        "The credit targets the first four years of post-secondary study and has income limits.",
    )


@rule("lifetime-learning-credit")
def _(f: TaxFacts) -> Match | None:
    if f.spend("education") <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.spend('education'))} of education spending is recorded.",
        "The credit covers post-secondary or job-skill courses and cannot be combined with the "
        "American Opportunity credit for the same student.",
    )


@rule("student-loan-interest")
def _(f: TaxFacts) -> Match | None:
    if f.student_loan_balance > 0:
        return _hit(
            "high",
            f"A student-loan balance of {usd(f.student_loan_balance)} is recorded.",
            "Up to $2,500 of interest may be deductible; the deduction phases out at higher income.",
        )
    if f.spend("education") > 0:
        return _hit(
            "medium",
            f"{usd(f.spend('education'))} of education spending is recorded.",
            "Student-loan interest must be paid, not just tuition; check the statements.",
        )
    return None


@rule("earned-income-tax-credit")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0 or f.annual_income > 60_000 or f.dependents <= 0:
        return None
    return _hit(
        "review",
        f"Income of {usd(f.annual_income)} with {f.dependents} dependent(s).",
        "The credit is refundable and income-tested; the exact cutoff depends on filing status and "
        "number of children.",
    )


@rule("savers-credit-then-the-savers-match")
def _(f: TaxFacts) -> Match | None:
    if f.annual_income <= 0 or f.annual_income > 80_000 or f.retirement_balance <= 0:
        return None
    return _hit(
        "review",
        f"Income of {usd(f.annual_income)} and a retirement balance of "
        f"{usd(f.retirement_balance)} are recorded.",
        "The Saver's credit is income-tested and small; the Saver's Match starts in 2027.",
    )


@rule("head-of-household")
def _(f: TaxFacts) -> Match | None:
    if f.dependents <= 0 or f.partner_present:
        return None
    return _hit(
        "review",
        f"{f.dependents} dependent(s) are recorded; filing status is not stored.",
        "Head-of-household status has a larger standard deduction and wider brackets, but requires "
        "being unmarried (or considered unmarried) and paying more than half the cost of keeping a home.",
    )


@rule("adoption-credit")
def _(f: TaxFacts) -> Match | None:
    if f.dependents <= 0:
        return None
    return _hit(
        "review",
        f"{f.dependents} dependent(s) are recorded.",
        "The credit applies only to adoption costs, which the ledger cannot identify.",
    )


@rule("5000-for-a-birth-or-adoption-penalty-free")
def _(f: TaxFacts) -> Match | None:
    if f.dependents <= 0 or f.retirement_balance <= 0:
        return None
    return _hit(
        "review",
        f"{f.dependents} dependent(s) and a retirement balance are recorded.",
        "The penalty-free withdrawal applies within a year of a birth or adoption; the tax is still due.",
    )


@rule("mortgage-interest-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.mortgage_balance <= 0:
        return None
    return _hit(
        "high",
        f"A mortgage balance of {usd(f.mortgage_balance)} is recorded.",
        "Interest on up to $750,000 of acquisition debt is deductible if you itemize; the ledger "
        "may not separate interest from principal.",
    )


@rule("salt-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.mortgage_balance <= 0 and f.property_count == 0:
        return None
    return _hit(
        "high",
        f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'} and a mortgage "
        f"balance of {usd(f.mortgage_balance)} are recorded.",
        "State and local taxes are capped; the 2026 cap depends on income and filing status.",
    )


@rule("points-on-a-purchase")
def _(f: TaxFacts) -> Match | None:
    if f.mortgage_balance <= 0:
        return None
    return _hit(
        "review",
        f"A mortgage balance of {usd(f.mortgage_balance)} is recorded.",
        "Points paid on a purchase are generally deductible in the year paid; refinance points are not.",
    )


@rule("home-sale-exclusion")
def _(f: TaxFacts) -> Match | None:
    if f.property_count <= 0:
        return None
    return _hit(
        "medium",
        f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'} recorded with a "
        f"market value of {usd(f.property_value)}.",
        "The $250,000/$500,000 exclusion needs two of the last five years as a principal residence.",
    )


@rule("keep-every-improvement-on-record")
def _(f: TaxFacts) -> Match | None:
    if f.property_count <= 0:
        return None
    return _hit(
        "medium",
        f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'} are recorded.",
        "Improvement records raise basis and reduce the gain when you sell.",
    )


@rule("mortgage-insurance-deductible-again")
def _(f: TaxFacts) -> Match | None:
    if f.mortgage_balance <= 0:
        return None
    return _hit(
        "review",
        f"A mortgage balance of {usd(f.mortgage_balance)} is recorded.",
        "Mortgage insurance premiums are deductible only within income limits and if itemizing.",
    )


@rule("pay-state-tax-by-december-31")
def _(f: TaxFacts) -> Match | None:
    if f.property_count <= 0 and f.annual_income < 100_000:
        return None
    return _hit(
        "medium",
        f"Properties recorded: {f.property_count}; income {usd(f.annual_income)}.",
        "Paying a state estimated-tax bill before December 31 can move the deduction into this year, "
        "subject to the SALT cap.",
    )


@rule("10000-from-an-ira-for-a-first-home")
def _(f: TaxFacts) -> Match | None:
    if f.retirement_balance <= 0 or f.property_count > 0:
        return None
    return _hit(
        "review",
        f"A {usd(f.retirement_balance)} retirement balance is recorded and no property is on file.",
        "Up to $10,000 of IRA money can be withdrawn penalty-free for a first home; the tax is still due.",
    )


@rule("rent-your-home-out-14-days-or-fewer")
def _(f: TaxFacts) -> Match | None:
    if f.property_count <= 0:
        return None
    return _hit(
        "review",
        f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'} are recorded.",
        "Renting a home for 14 days or fewer keeps the income tax-free; longer rentals change the rules.",
    )


@rule("rental-depreciation")
def _(f: TaxFacts) -> Match | None:
    if f.rental_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.rental_income)} of rental income is categorized this year.",
        "Residential rental property is depreciated over 27.5 years; land is not depreciable.",
    )


@rule("25000-rental-loss-allowance")
def _(f: TaxFacts) -> Match | None:
    if f.rental_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.rental_income)} of rental income is categorized this year.",
        "The $25,000 active-participation allowance phases out above $100,000-$150,000 of income.",
    )


@rule("1031-exchange")
def _(f: TaxFacts) -> Match | None:
    if f.rental_income <= 0:
        return None
    return _hit(
        "medium",
        f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'} and "
        f"{usd(f.rental_income)} of rental income are recorded.",
        "A 1031 exchange defers gain on investment property but needs a qualified intermediary.",
    )


@rule("short-term-rental-loophole")
def _(f: TaxFacts) -> Match | None:
    if f.rental_income <= 0:
        return None
    return _hit(
        "review",
        f"{usd(f.rental_income)} of rental income is categorized.",
        "Material participation can unlock losses against ordinary income for short-term rentals.",
    )


@rule("charitable-deduction-without-itemizing")
def _(f: TaxFacts) -> Match | None:
    if f.spend("charitable") <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.spend('charitable'))} of charitable giving is recorded in "
        f"{', '.join(f.tag_categories('charitable')) or 'the ledger'}.",
        "The non-itemizer deduction is limited; confirm the 2026 rules and income floor.",
    )


@rule("donor-advised-fund")
def _(f: TaxFacts) -> Match | None:
    if f.spend("charitable") < 2_500:
        return None
    return _hit(
        "high",
        f"{usd(f.spend('charitable'))} of charitable giving is recorded.",
        "Bunching gifts through a donor-advised fund can push you over the itemizing threshold.",
    )


@rule("donate-stock")
def _(f: TaxFacts) -> Match | None:
    if f.spend("charitable") <= 0 or f.brokerage_balance <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('charitable'))} of giving and {usd(f.brokerage_balance)} of brokerage are recorded.",
        "Donating appreciated stock avoids the capital gain and still deducts the fair value.",
    )


@rule("qualified-charitable-distribution")
def _(f: TaxFacts) -> Match | None:
    if f.max_age is None or f.max_age < 70 or f.retirement_balance <= 0:
        return None
    return _hit(
        "high",
        f"Age {f.max_age} and a {usd(f.retirement_balance)} retirement balance.",
        "A QCD from an IRA can satisfy giving and required distributions without adding to taxable income.",
    )


@rule("volunteer-mileage")
def _(f: TaxFacts) -> Match | None:
    if f.spend("charitable") <= 0:
        return None
    return _hit(
        "review",
        f"{usd(f.spend('charitable'))} of charitable giving is recorded.",
        "Unreimbursed volunteer driving is deductible at the charitable mileage rate.",
    )


@rule("give-your-home-to-charity-and-keep-living-in-it")
def _(f: TaxFacts) -> Match | None:
    if f.property_count <= 0 or f.max_age is None or f.max_age < 65:
        return None
    return _hit(
        "review",
        f"{f.property_count} propert{'y' if f.property_count == 1 else 'ies'} and age {f.max_age}.",
        "A retained life estate lets you give a home and keep living in it; it is irreversible.",
    )


@rule("business-expense-deductions")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "Ordinary and necessary business costs reduce both income tax and self-employment tax.",
    )


@rule("home-office-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "The space must be used regularly and exclusively for business; the simplified method is per square foot.",
    )


@rule("mileage-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "Business miles need a contemporaneous log; commuting is not deductible.",
    )


@rule("phone-and-internet-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0 or f.spend("phone_internet") <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.spend('phone_internet'))} of phone/internet spending is recorded.",
        "The business-use share is deductible; the personal share is not.",
    )


@rule("business-meals-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0 or f.spend("dining") <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('dining'))} of dining is recorded.",
        "Only business meals are 50% deductible, and the business purpose must be documented.",
    )


@rule("business-travel-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0 or f.spend("travel") <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.spend('travel'))} of travel spending is recorded.",
        "Ordinary business travel is deductible; commuting and personal trips are not.",
    )


@rule("self-employed-health-insurance-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0 or f.spend("medical") <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.self_employment_income)} of self-employment income and "
        f"{usd(f.spend('medical'))} of medical spending are recorded.",
        "The deduction covers health, dental, and long-term-care premiums for you, your spouse, "
        "and dependents, within the business profit.",
    )


@rule("qbi-deduction")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "The 20% qualified-business-income deduction has income and business-type limits.",
    )


@rule("solo-401k")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "high",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "A solo 401(k) can take employee plus employer contributions; the plan must be opened by "
        "the tax-filing deadline.",
    )


@rule("sep-ira")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "A SEP-IRA is simpler than a solo 401(k) but allows only employer contributions.",
    )


@rule("s-corp-election")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income < 80_000:
        return None
    return _hit(
        "review",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "An S-corp can reduce self-employment tax but adds payroll and reasonable-compensation rules.",
    )


@rule("hire-your-kids")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0 or f.dependents <= 0:
        return None
    return _hit(
        "medium",
        f"Self-employment income and {f.dependents} dependent(s) are recorded.",
        "A child's wages shift income into their lower bracket; work must be real and documented.",
    )


@rule("pay-bills-before-december-31")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "medium",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "Cash-basis businesses can pull deductible expenses into the current year by paying before "
        "December 31.",
    )


@rule("net-operating-loss")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "review",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "A loss year can carry forward; the limitation rules changed after 2017.",
    )


@rule("retirement-plan-startup-credit")
def _(f: TaxFacts) -> Match | None:
    if f.self_employment_income <= 0:
        return None
    return _hit(
        "review",
        f"{usd(f.self_employment_income)} of self-employment income is categorized.",
        "Starting a retirement plan for a small business can generate a credit for setup costs.",
    )


# ---------------------------------------------------------------------------
# Matching and result
# ---------------------------------------------------------------------------


@dataclass
class Candidate:
    item: CatalogItem
    tier: str
    why: list[str]
    dismissed: bool = False
    benefit: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.item.as_dict(),
            "tier": self.tier,
            "tier_label": TIER_LABELS[self.tier],
            "why": self.why,
            "dismissed": self.dismissed,
            "benefit": self.benefit,
        }


def match_tax_breaks(facts: TaxFacts, catalog: TaxBreakCatalog | None = None) -> list[Candidate]:
    catalog = catalog or load_tax_break_catalog()
    found: list[Candidate] = []
    seen: set[str] = set()
    for entry in RULES:
        item = catalog.items.get(entry.slug)
        if item is None:
            log.warning("tax rule references missing catalog slug", extra={"slug": entry.slug})
            continue
        if entry.slug in seen:
            continue
        match = entry.fn(facts)
        if match is None:
            continue
        seen.add(entry.slug)
        found.append(Candidate(item=item, tier=match.tier, why=match.why))
    found.sort(key=lambda c: (TIER_ORDER[c.tier], c.item.title))
    return found


# ---------------------------------------------------------------------------
# Interactive tax plan: estimated federal tax saved by selected breaks
# ---------------------------------------------------------------------------

STANDARD_DEDUCTION = {"single": 16_100.0, "mfj": 32_200.0}
TAX_BRACKETS = {
    "single": (
        (12_400.0, 0.10),
        (50_400.0, 0.12),
        (105_700.0, 0.22),
        (201_775.0, 0.24),
        (256_225.0, 0.32),
        (640_600.0, 0.35),
        (math.inf, 0.37),
    ),
    "mfj": (
        (24_800.0, 0.10),
        (100_800.0, 0.12),
        (211_400.0, 0.22),
        (403_550.0, 0.24),
        (512_450.0, 0.32),
        (768_700.0, 0.35),
        (math.inf, 0.37),
    ),
}
FILING_LABELS = {"single": "single", "mfj": "married filing jointly"}
GROUP_LABELS = {"ira": "IRA", "401k": "401(k)", "hsa": "HSA"}


@dataclass(frozen=True)
class Benefit:
    kind: str  # deduction | deferral | credit | none
    amount: float
    label: str
    note: str = ""
    group: str | None = None
    cap: float | None = None
    exclusive: str | None = None
    selectable: bool = True
    reason: str | None = None


def _filing_status(facts: TaxFacts) -> str:
    return "mfj" if facts.partner_present else "single"


def _tax(taxable: float, filing: str) -> float:
    taxable = max(0.0, taxable)
    total = 0.0
    lower = 0.0
    for upper, rate in TAX_BRACKETS[filing]:
        if taxable <= lower:
            break
        total += (min(taxable, upper) - lower) * rate
        lower = upper
    return total


def _taxable_income(facts: TaxFacts, filing: str) -> float:
    return max(0.0, facts.annual_income - STANDARD_DEDUCTION[filing])


def _child_credit(facts: TaxFacts, filing: str) -> float:
    if facts.dependents <= 0:
        return 0.0
    base = 2_200.0 * facts.dependents
    threshold = 400_000.0 if filing == "mfj" else 200_000.0
    reduction = math.ceil(max(0.0, facts.annual_income - threshold) / 1_000.0) * 50.0
    return max(0.0, base - reduction)


def _benefit_for(slug: str, facts: TaxFacts, filing: str) -> Benefit | None:
    """Quantify catalog items we can model with recorded facts.

    Items without a Benefit are still listed and can be dismissed; they simply
    have no direct savings estimate. This deliberately does not invent a
    deduction from a balance alone (for example mortgage interest without a
    rate or payment history).
    """
    if slug == "401k-contribution-limit":
        return Benefit(
            "deferral",
            24_500.0,
            "Pre-tax 401(k) deferral",
            "Assumes an employer plan is available. This defers tax; it does not erase it.",
            group="401k",
            cap=24_500.0,
        )
    if slug == "traditional-ira-deduction":
        return Benefit(
            "deduction",
            7_500.0,
            "Traditional IRA deduction",
            "Deductibility phases out when a workplace plan covers you.",
            group="ira",
            cap=7_500.0,
        )
    if slug == "roth-ira":
        return Benefit(
            "none",
            7_500.0,
            "Roth IRA contribution",
            "No current deduction, but the shared IRA contribution room still applies.",
            group="ira",
            cap=7_500.0,
        )
    if slug == "hsa":
        return Benefit(
            "deduction",
            4_400.0,
            "HSA contribution",
            "Assumes self-only coverage and an eligible high-deductible plan.",
            exclusive="health-account",
        )
    if slug == "health-fsa":
        return Benefit(
            "deduction",
            3_300.0,
            "Health FSA contribution",
            "Assumes a general-purpose health FSA is available; it cannot be combined with an HSA.",
            exclusive="health-account",
        )
    if slug == "dependent-care-fsa":
        spend = facts.spend("childcare")
        if spend <= 0:
            return Benefit(
                "deduction",
                0.0,
                "Dependent-care FSA",
                selectable=False,
                reason="No childcare spending is categorized this year.",
                exclusive="dependent-care",
            )
        return Benefit(
            "deduction",
            min(7_500.0, spend),
            "Dependent-care FSA",
            "Capped at the recorded childcare spending.",
            exclusive="dependent-care",
        )
    if slug == "child-and-dependent-care-credit":
        spend = facts.spend("childcare")
        if spend <= 0:
            return Benefit(
                "credit",
                0.0,
                "Child and dependent care credit",
                selectable=False,
                reason="No childcare spending is categorized this year.",
                exclusive="dependent-care",
            )
        return Benefit(
            "credit",
            min(3_000.0, spend) * 0.20,
            "Child and dependent care credit",
            "Estimated at the 20% rate for this income; actual rate is 20–35%.",
            exclusive="dependent-care",
        )
    if slug == "child-tax-credit":
        amount = _child_credit(facts, filing)
        return Benefit(
            "credit",
            amount,
            "Child tax credit",
            "Assumes each dependent is a qualifying child under 17; the income phase-out is applied.",
            exclusive="dependent-credit",
        )
    if slug == "credit-for-other-dependents":
        amount = 500.0 * max(0, facts.dependents)
        return Benefit(
            "credit",
            amount,
            "Credit for other dependents",
            "For dependents who do not qualify for the child tax credit.",
            exclusive="dependent-credit",
        )
    if slug == "american-opportunity-tax-credit":
        spend = facts.spend("education")
        return Benefit(
            "credit",
            min(2_500.0, spend),
            "American Opportunity credit",
            "Requires tuition and related expenses; cannot be claimed for the same student as the Lifetime Learning credit.",
            exclusive="education-credit",
        )
    if slug == "lifetime-learning-credit":
        spend = facts.spend("education")
        return Benefit(
            "credit",
            min(2_000.0, spend * 0.20),
            "Lifetime Learning credit",
            "20% of up to $10,000 of qualifying expenses; cannot be claimed for the same student as the American Opportunity credit.",
            exclusive="education-credit",
        )
    if slug == "charitable-deduction-without-itemizing":
        cap = 2_000.0 if filing == "mfj" else 1_000.0
        spend = facts.spend("charitable")
        if spend <= 0:
            return Benefit(
                "deduction",
                0.0,
                "Non-itemizer charitable deduction",
                selectable=False,
                reason="No charitable spending is categorized this year.",
                exclusive="deduction-route",
            )
        return Benefit(
            "deduction",
            min(cap, spend),
            "Non-itemizer charitable deduction",
            f"Capped at {usd(cap)} for this filing status.",
            exclusive="deduction-route",
        )
    if slug == "medical-expense-deduction":
        amount = max(0.0, facts.spend("medical") - 0.075 * facts.annual_income)
        return Benefit(
            "deduction",
            amount,
            "Medical expense deduction",
            "Itemized deduction; only the amount above 7.5% of AGI is included.",
            exclusive="deduction-route",
        )
    if slug == "529-plan":
        return Benefit(
            "none",
            0.0,
            "529 contribution",
            "No federal deduction; state tax benefits vary.",
            selectable=False,
            reason="No federal deduction to estimate.",
        )
    if slug == "adoption-credit":
        return Benefit(
            "credit",
            0.0,
            "Adoption credit",
            selectable=False,
            reason="No adoption expenses are recorded.",
        )
    return None


def _benefit_payload(
    benefit: Benefit,
    facts: TaxFacts,
    filing: str,
    *,
    selected: bool = False,
) -> dict[str, Any]:
    taxable = _taxable_income(facts, filing)
    tax_before = _tax(taxable, filing)
    if benefit.kind in {"deduction", "deferral"}:
        estimate = tax_before - _tax(max(0.0, taxable - benefit.amount), filing)
    elif benefit.kind == "credit":
        estimate = min(benefit.amount, tax_before)
    else:
        estimate = 0.0
    disabled = not benefit.selectable or benefit.amount <= 0
    return {
        "kind": benefit.kind,
        "label": benefit.label,
        "amount": round(benefit.amount, 2),
        "cap": benefit.cap,
        "note": benefit.note,
        "selectable": benefit.selectable,
        "selected": selected,
        "disabled": disabled,
        "disabled_reason": benefit.reason if disabled else None,
        "estimated_savings": round(estimate, 2) if not disabled else 0.0,
    }


def dismissed_tax_breaks(db: Session, household_id) -> set[str]:
    return set(
        db.scalars(
            select(TaxBreakDismissal.slug).where(TaxBreakDismissal.household_id == household_id)
        ).all()
    )


def _build_tax_plan(
    facts: TaxFacts,
    candidates: list[Candidate],
    selected: list[str],
    dismissed: set[str],
    filing: str,
) -> dict[str, Any]:
    effects = {
        candidate.item.slug: effect
        for candidate in candidates
        if (effect := _benefit_for(candidate.item.slug, facts, filing)) is not None
    }

    # Drop unknown/dismissed/non-selectable selections, enforce hard exclusions,
    # and stop a shared cap from being double-counted. Order is the order the
    # client sent, so the first chosen break gets first use of the room.
    clean: list[str] = []
    amounts: dict[str, float] = {}
    exclusive_used: dict[str, str] = {}
    group_remaining = {
        key: effect.cap for key, effect in effects.items() if effect.group and effect.cap
    }
    for slug in dict.fromkeys(selected):
        effect = effects.get(slug)
        if effect is None or slug in dismissed or not effect.selectable or effect.amount <= 0:
            continue
        if effect.exclusive:
            if effect.exclusive in exclusive_used:
                continue
            exclusive_used[effect.exclusive] = slug
        amount = effect.amount
        if effect.group and effect.cap is not None:
            remaining = group_remaining.get(effect.group, effect.cap or 0.0)
            amount = max(0.0, min(amount, remaining))
            if amount <= 0:
                continue
            group_remaining[effect.group] = remaining - amount
        clean.append(slug)
        amounts[slug] = amount

    taxable = _taxable_income(facts, filing)
    tax_before = _tax(taxable, filing)
    deduction_savings: dict[str, float] = {}
    for slug in clean:
        effect = effects[slug]
        if effect.kind not in {"deduction", "deferral"}:
            continue
        next_taxable = max(0.0, taxable - amounts[slug])
        deduction_savings[slug] = _tax(taxable, filing) - _tax(next_taxable, filing)
        taxable = next_taxable

    tax_after_deductions = _tax(taxable, filing)
    credit_room = tax_after_deductions
    credit_savings: dict[str, float] = {}
    for slug in clean:
        if effects[slug].kind != "credit":
            continue
        saved = min(amounts[slug], credit_room)
        credit_savings[slug] = saved
        credit_room -= saved

    savings_by_slug = {**deduction_savings, **credit_savings}
    total_savings = sum(savings_by_slug.values())

    group_used: dict[str, float] = defaultdict(float)
    for slug in clean:
        effect = effects[slug]
        if effect.group:
            group_used[effect.group] += amounts[slug]

    selected_exclusive = {
        effects[slug].exclusive: slug for slug in clean if effects[slug].exclusive is not None
    }
    items: dict[str, dict[str, Any]] = {}
    for slug, effect in effects.items():
        is_selected = slug in clean
        disabled = False
        reason: str | None = None
        if slug in dismissed:
            disabled = True
            reason = "Marked not applicable."
        elif not effect.selectable or effect.amount <= 0:
            disabled = True
            reason = effect.reason or "No eligible amount is recorded."
        elif not is_selected:
            other = selected_exclusive.get(effect.exclusive) if effect.exclusive else None
            if other:
                disabled = True
                reason = f"Cannot combine with {effects[other].label}."
            elif effect.group and effect.cap is not None:
                remaining = effect.cap - group_used.get(effect.group, 0.0)
                if remaining <= 0:
                    disabled = True
                    used_by = next(
                        (effects[s].label for s in clean if effects[s].group == effect.group),
                        "another choice",
                    )
                    reason = (
                        f"The {usd(effect.cap)} {GROUP_LABELS.get(effect.group, effect.group)} "
                        f"limit is already fully used by {used_by}."
                    )

        if is_selected:
            amount = amounts.get(slug, 0.0)
            estimate = savings_by_slug.get(slug, 0.0)
        else:
            amount = effect.amount
            if effect.group and effect.cap is not None:
                amount = max(0.0, min(amount, effect.cap - group_used.get(effect.group, 0.0)))
            estimate = _benefit_payload(
                Benefit(
                    effect.kind,
                    amount,
                    effect.label,
                    effect.note,
                    effect.group,
                    effect.cap,
                    effect.exclusive,
                    effect.selectable,
                    effect.reason,
                ),
                facts,
                filing,
            )["estimated_savings"]
        if disabled and not is_selected:
            estimate = 0.0
        items[slug] = {
            "kind": effect.kind,
            "label": effect.label,
            "amount": round(amount, 2),
            "cap": effect.cap,
            "note": effect.note,
            "selectable": effect.selectable,
            "selected": is_selected,
            "disabled": disabled and not is_selected,
            "disabled_reason": reason if disabled and not is_selected else None,
            "estimated_savings": round(estimate, 2),
        }

    marginal_rate = _tax(_taxable_income(facts, filing) + 1.0, filing) - tax_before
    return {
        "tax_year": facts.tax_year,
        "filing_status": filing,
        "filing_label": FILING_LABELS[filing],
        "marginal_rate": round(marginal_rate, 4),
        "taxable_income": round(_taxable_income(facts, filing), 2),
        "tax_before": round(tax_before, 2),
        "tax_after": round(max(0.0, tax_before - total_savings), 2),
        "total_savings": round(total_savings, 2),
        "selected": clean,
        "items": items,
        "assumptions": [
            f"Filing status assumed {FILING_LABELS[filing]}; Pecunia does not store it.",
            "2026 federal income-tax brackets and standard deduction; no state, local, or FICA tax.",
            "Benefits are modeled at the maximum contribution or credit amount with the facts on hand.",
            "Deferrals reduce this year's tax but move it to a later year; credits are capped at the estimated tax due.",
        ],
    }


def simulate_tax_plan(
    db: Session,
    household_id,
    *,
    selected: list[str],
    tax_year: int | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    as_of = as_of or today_utc()
    tax_year = tax_year or as_of.year
    facts = build_tax_facts(db, household_id, tax_year=tax_year, as_of=as_of)
    candidates = match_tax_breaks(facts)
    return _build_tax_plan(
        facts,
        candidates,
        selected,
        dismissed_tax_breaks(db, household_id),
        _filing_status(facts),
    )


def identify_tax_break_opportunities(
    db: Session,
    household_id,
    *,
    tax_year: int | None = None,
    as_of: date | None = None,
) -> dict:
    """Match the household's facts against the everytaxbreak.com 2026 catalog."""
    as_of = as_of or today_utc()
    catalog = load_tax_break_catalog()
    tax_year = tax_year or as_of.year
    facts = build_tax_facts(db, household_id, tax_year=tax_year, as_of=as_of)
    candidates = match_tax_breaks(facts, catalog)
    dismissed = dismissed_tax_breaks(db, household_id)
    filing = _filing_status(facts)
    for candidate in candidates:
        candidate.dismissed = candidate.item.slug in dismissed
        effect = _benefit_for(candidate.item.slug, facts, filing)
        if effect is not None:
            candidate.benefit = _benefit_payload(effect, facts, filing)
            if candidate.dismissed:
                candidate.benefit["disabled"] = True
                candidate.benefit["disabled_reason"] = "Marked not applicable."
                candidate.benefit["estimated_savings"] = 0.0
    included, excluded = scope_accounts(db, household_id)

    active = [candidate for candidate in candidates if not candidate.dismissed]
    counts = {tier: 0 for tier in TIER_ORDER}
    for candidate in active:
        counts[candidate.tier] += 1

    sections: dict[str, int] = defaultdict(int)
    for candidate in active:
        sections[candidate.item.section] += 1

    caveats = [
        "Federal only: state and local credits, deductions, and filing rules are not in this catalog.",
        "Filing status is not stored in Pecunia. Rules that depend on married-filing-jointly, "
        "head-of-household, or modified AGI need that fact from you.",
        "The catalog's 'up to $X' amounts are illustrations at the top federal rate. They are not "
        "this household's savings and are never summed here.",
        "Income is annualized from measured transactions unless a profile override exists; it is "
        "not adjusted gross income or taxable income.",
        "Eligibility also depends on plan documents, phase-outs, ownership tests, and state law. "
        "This is information, not tax advice.",
    ]
    if catalog.year and catalog.year != tax_year:
        caveats.append(
            f"The vendored catalog covers {catalog.year}, not {tax_year}; limits and provisions "
            "may have changed."
        )
    if facts.as_of < date(tax_year, 12, 31):
        caveats.append(
            "The tax year is still in progress, so contribution and income figures are "
            "year-to-date, not final."
        )
    if not facts.account_types:
        caveats.append("No reportable accounts were found, so balance-based matches are missing.")
    caveats.append(
        "Annual income is annualized from the trailing 12 months of transactions; spending and "
        "investment figures cover the selected tax year."
    )

    return AnalyticResult(
        name="identify_tax_break_opportunities",
        inputs={
            "tax_year": tax_year,
            "as_of": facts.as_of.isoformat(),
            "catalog_updated": catalog.updated,
        },
        date_range={"start": f"{tax_year}-01-01", "end": f"{tax_year}-12-31"},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "tax_year": tax_year,
            "as_of": facts.as_of.isoformat(),
            "catalog": catalog.as_dict(),
            "facts": facts.as_dict(),
            "counts": {**counts, "total": len(active), "dismissed": len(candidates) - len(active)},
            "sections": [
                {"section": section, "count": count}
                for section, count in sorted(sections.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            "opportunities": [c.as_dict() for c in candidates],
            "tier_labels": TIER_LABELS,
            "treatment": TREATMENT,
        },
        caveats=caveats,
        methodology=(
            "Each catalog entry is paired with deterministic household facts: profile age, "
            "dependents, and annualized income; latest account balances; property records; "
            "spending by category and investment transactions for the selected tax year. A "
            "break is listed only when its trigger fact is present. 'High' means the "
            "trigger is directly recorded, 'medium' means it depends on a fact Pecunia cannot "
            "verify, and 'review' means the provision is worth checking but the data cannot "
            "confirm it. Catalog counts and 'up to' amounts are not household savings."
        ),
    ).as_dict()
