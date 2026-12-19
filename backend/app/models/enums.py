"""Shared enums used across the canonical data model."""

import enum


class UserRole(str, enum.Enum):
    owner = "owner"
    member = "member"
    viewer = "viewer"


class AccountType(str, enum.Enum):
    checking = "checking"
    savings = "savings"
    money_market = "money_market"
    certificate_of_deposit = "certificate_of_deposit"
    education_savings = "education_savings"
    credit_card = "credit_card"
    brokerage = "brokerage"
    retirement = "retirement"
    hsa = "hsa"
    loan = "loan"
    mortgage = "mortgage"
    other_asset = "other_asset"
    other_liability = "other_liability"


# Account types whose balance is a liability (stored negative in net worth).
LIABILITY_ACCOUNT_TYPES = frozenset(
    {AccountType.credit_card, AccountType.loan, AccountType.mortgage, AccountType.other_liability}
)

# Account types that count as "cash available".
CASH_ACCOUNT_TYPES = frozenset(
    {
        AccountType.checking,
        AccountType.savings,
        AccountType.money_market,
        AccountType.certificate_of_deposit,
    }
)

INVESTMENT_ACCOUNT_TYPES = frozenset(
    {
        AccountType.brokerage,
        AccountType.retirement,
        AccountType.hsa,
        AccountType.education_savings,
    }
)


class CategoryKind(str, enum.Enum):
    expense = "expense"
    income = "income"
    transfer = "transfer"
    uncategorized = "uncategorized"


class CategorySource(str, enum.Enum):
    none = "none"  # not categorized yet
    import_ = "import"
    system = "system"  # auto-categorization rule
    user = "user"  # user-edited / manual


class TransactionStatus(str, enum.Enum):
    posted = "posted"
    pending = "pending"


class RecurrenceFrequency(str, enum.Enum):
    weekly = "weekly"
    biweekly = "biweekly"
    monthly = "monthly"
    quarterly = "quarterly"
    annually = "annually"


class ImportSourceType(str, enum.Enum):
    csv = "csv"
    seed = "seed"
    manual = "manual"
    simplefin = "simplefin"
    plaid = "plaid"
    ofx_qfx = "ofx_qfx"
    broker_csv = "broker_csv"
    mock_provider = "mock_provider"


class ImportBatchStatus(str, enum.Enum):
    created = "created"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class ImportRecordStatus(str, enum.Enum):
    imported = "imported"
    duplicate = "duplicate"
    error = "error"
    skipped = "skipped"


class InvestmentTransactionType(str, enum.Enum):
    buy = "buy"
    sell = "sell"
    dividend = "dividend"
    interest = "interest"
    contribution = "contribution"  # cash moved in from outside
    withdrawal = "withdrawal"  # cash moved out of the household
    transfer_in = "transfer_in"  # internal transfer
    transfer_out = "transfer_out"
    fee = "fee"
    split = "split"
    other = "other"


class AssetClass(str, enum.Enum):
    us_equity = "us_equity"
    intl_equity = "intl_equity"
    bonds = "bonds"
    cash = "cash"
    real_estate = "real_estate"
    crypto = "crypto"
    other = "other"


class GoalType(str, enum.Enum):
    savings = "savings"
    debt_payoff = "debt_payoff"
    retirement = "retirement"
    major_purchase = "major_purchase"
    custom = "custom"


class GoalStatus(str, enum.Enum):
    active = "active"
    achieved = "achieved"
    paused = "paused"


class ReportType(str, enum.Enum):
    financial_brief = "financial_brief"
    monthly_review = "monthly_review"
    custom = "custom"


class DataQualityLevel(str, enum.Enum):
    good = "good"
    partial = "partial"
    stale = "stale"
    missing = "missing"
