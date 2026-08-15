"""Health and status endpoints."""

from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import text

from app.config import settings
from app.database import engine

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "error",
        "version": "0.1.0",
        "llm": {
            "url": settings.ollama_url,
            "model": settings.ollama_model,
            "mock_mode": settings.llm_mock_mode,
        },
        "time": datetime.now(UTC).isoformat(),
    }


@router.get("/health/llm")
async def llm_health() -> dict:
    """Best-effort Ollama reachability probe (read-only)."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(f"{settings.ollama_url.rstrip('/')}/api/tags")
            if resp.status_code == 200:
                models = [m.get("name") for m in resp.json().get("models", [])]
                return {"reachable": True, "models": models}
            return {"reachable": False, "detail": f"HTTP {resp.status_code}"}
    except httpx.HTTPError as exc:
        return {"reachable": False, "detail": str(exc)}
