"""Import all models so Alembic autogenerate and Base.metadata see them."""

from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household, Session, User
from app.models.imports import ImportBatch, ImportMapping, ImportRecord
from app.models.investments import (
    InvestmentHoldingSnapshot,
    InvestmentSecurity,
    InvestmentTransaction,
)
from app.models.llm import AnalysisReport, LlmConversation, LlmMessage, LlmToolAuditLog
from app.models.planning import (
    AssetAllocationTarget,
    Budget,
    CashReservePolicy,
    FinancialGoal,
    TaxBreakDismissal,
    TriageDismissal,
)
from app.models.properties import Property, PropertyValuation
from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    RecurringTransactionRule,
    Transaction,
    TransactionSplit,
)

__all__ = [
    "AccountBalanceSnapshot",
    "AnalysisReport",
    "AssetAllocationTarget",
    "Budget",
    "CashReservePolicy",
    "CategorizationRule",
    "Category",
    "FinancialAccount",
    "FinancialGoal",
    "TaxBreakDismissal",
    "Household",
    "ImportBatch",
    "ImportMapping",
    "ImportRecord",
    "Institution",
    "InvestmentHoldingSnapshot",
    "InvestmentSecurity",
    "InvestmentTransaction",
    "LlmConversation",
    "LlmMessage",
    "LlmToolAuditLog",
    "Merchant",
    "Property",
    "PropertyValuation",
    "RecurringTransactionRule",
    "Session",
    "Transaction",
    "TransactionSplit",
    "TriageDismissal",
    "User",
]
