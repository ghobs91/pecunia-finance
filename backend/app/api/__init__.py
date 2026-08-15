"""API router aggregation."""

from fastapi import APIRouter

from app.api import (
    accounts,
    analytics,
    auth,
    connectors,
    dashboard,
    export,
    health,
    imports,
    llm_routes,
    planning,
    transactions,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(accounts.router)
api_router.include_router(transactions.router)
api_router.include_router(imports.router)
api_router.include_router(analytics.router)
api_router.include_router(dashboard.router)
api_router.include_router(planning.router)
api_router.include_router(llm_routes.router)
api_router.include_router(export.router)
api_router.include_router(connectors.router)
