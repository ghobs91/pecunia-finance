"""Pecunia — self-hosted household financial intelligence.

FastAPI application entry point. Binds the API router, CORS for dev
mode, and the background job runner. Intended for LAN/VPN use only.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import api_router
from app.config import settings
from app.jobs import build_job_runner
from app.logging_conf import configure_logging, get_logger

configure_logging()
log = get_logger("pecunia.main")

_runner = build_job_runner()


def _warn_about_undecryptable_secrets() -> None:
    """Fail loudly if ENCRYPTION_KEY no longer matches what is stored.

    Doing this at startup means a key rotation shows up in the log immediately,
    instead of surfacing as a confusing "could not be decrypted" on first sync.
    """
    try:
        from app.database import SessionLocal
        from app.security.encryption import audit_stored_secrets

        with SessionLocal() as db:
            audit_stored_secrets(db)
    except Exception as exc:  # never block startup over a diagnostic
        log.warning("secret_audit_skipped", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting_up", env=settings.env, llm_mock=settings.llm_mock_mode)
    _warn_about_undecryptable_secrets()
    _runner.start()
    yield
    _runner.shutdown()
    log.info("shutdown_complete")


app = FastAPI(
    title="Pecunia API",
    description=(
        "Self-hosted household financial intelligence. Deterministic analytics are "
        "the source of truth; a local LLM explains precomputed data through a "
        "restricted read-only tool gateway."
    ),
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Security headers on every response.
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if not settings.is_production:
        # never cache API responses in dev
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    log.exception("unhandled_error", path=request.url.path, error=str(exc))
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.include_router(api_router)
