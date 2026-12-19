"""API router aggregation."""

from fastapi import APIRouter

from app.api import (
    accounts,
    advisor,
    alerts,
    analytics,
    auth,
    budgets,
    connectors,
    dashboard,
    export,
    health,
    household,
    imports,
    llm_endpoints,
    llm_routes,
    planning,
    properties,
    recurring,
    rules,
    subscriptions,
    transactions,
    triage,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(household.router)
api_router.include_router(accounts.router)
api_router.include_router(transactions.router)
api_router.include_router(triage.router)
api_router.include_router(subscriptions.router)
api_router.include_router(rules.router)
api_router.include_router(budgets.router)
api_router.include_router(recurring.router)
api_router.include_router(imports.router)
api_router.include_router(analytics.router)
api_router.include_router(dashboard.router)
api_router.include_router(alerts.router)
api_router.include_router(planning.router)
api_router.include_router(advisor.router)
api_router.include_router(llm_endpoints.router)
api_router.include_router(llm_routes.router)
api_router.include_router(export.router)
api_router.include_router(connectors.router)
api_router.include_router(properties.router)
