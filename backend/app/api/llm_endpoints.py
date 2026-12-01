"""Model-server configuration for the financial analyst.

Read is open to any signed-in member (the assistant page shows which model is
answering); writes are owner-only because they change what every household
member's assistant talks to. The model server is per-installation, not per
household — it is a process on the host, not data belonging to a family.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.models.llm import LlmEndpoint
from app.schemas.llm_endpoints import (
    DiscoverRequest,
    DiscoverResponse,
    EndpointCreate,
    EndpointUpdate,
    ProbeRequest,
    ProbeResponse,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_owner
from app.services import llm_endpoints as service
from app.services.llm_endpoints import EndpointConfig, LlmConfigError

router = APIRouter(prefix="/llm", tags=["llm"])


def _get(db: Session, endpoint_id: uuid.UUID) -> LlmEndpoint:
    row = db.get(LlmEndpoint, endpoint_id)
    if row is None:
        raise HTTPException(404, "Model server not found")
    return row


@router.get("/settings")
def read_settings(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """The active model plus everything else the settings page needs."""
    return service.describe(db)


@router.post("/discover-models", response_model=DiscoverResponse)
def discover_models(
    payload: DiscoverRequest,
    request: Request,
    user: User = Depends(require_owner),
) -> DiscoverResponse:
    """Ask a running server which models it has, so nobody types them by hand."""
    enforce_csrf(request)
    try:
        base_url = service.normalize_base_url(payload.provider, payload.base_url)
        models = service.list_models(payload.provider, base_url, api_key=payload.api_key)
    except LlmConfigError as err:
        raise HTTPException(400, str(err)) from err
    return DiscoverResponse(base_url=base_url, models=models)


@router.post("/test", response_model=ProbeResponse)
def test_endpoint(
    payload: ProbeRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> ProbeResponse:
    """Send one tiny prompt and report latency, reply, or the failure."""
    enforce_csrf(request)
    try:
        if payload.endpoint_id is not None:
            config = service.endpoint_config(_get(db, payload.endpoint_id))
        else:
            if not (payload.base_url and payload.model):
                raise HTTPException(400, "Provide an endpoint_id, or base_url and model")
            provider = payload.provider or "openai_compatible"
            config = EndpointConfig(
                provider=provider,
                base_url=service.normalize_base_url(provider, payload.base_url),
                model=payload.model,
                api_key=payload.api_key,
                source="draft",
            )
    except LlmConfigError as err:
        raise HTTPException(400, str(err)) from err
    return ProbeResponse(**service.probe(config))


@router.post("/endpoints", status_code=201)
def create_endpoint(
    payload: EndpointCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> dict:
    enforce_csrf(request)
    try:
        fields = service.upsert_fields(payload.model_dump(), payload.provider)
    except LlmConfigError as err:
        raise HTTPException(400, str(err)) from err
    row = LlmEndpoint(
        name=payload.name.strip(),
        provider=fields.get("provider", payload.provider),
        base_url=fields.get("base_url", payload.base_url),
        model=payload.model.strip(),
        api_key_encrypted=service.store_api_key(payload.api_key),
        temperature=payload.temperature,
        timeout_seconds=payload.timeout_seconds,
        is_active=False,
    )
    db.add(row)
    db.commit()
    if payload.activate:
        service.activate(db, row)
    db.refresh(row)
    return {"id": str(row.id), "name": row.name, "is_active": row.is_active}


@router.patch("/endpoints/{endpoint_id}")
def update_endpoint(
    endpoint_id: uuid.UUID,
    payload: EndpointUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> dict:
    enforce_csrf(request)
    row = _get(db, endpoint_id)
    data = payload.model_dump(exclude_unset=True)
    provider = data.get("provider", row.provider)
    try:
        data.update(service.upsert_fields(data, provider))
    except LlmConfigError as err:
        raise HTTPException(400, str(err)) from err
    for field, value in data.items():
        if field == "api_key":
            row.api_key_encrypted = service.store_api_key(value)
        elif field in {"name", "model"} and isinstance(value, str):
            setattr(row, field, value.strip())
        elif field in {"temperature", "timeout_seconds"} and value is not None:
            setattr(row, field, value)
        elif field in {"provider", "base_url"} and value is not None:
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return {"id": str(row.id), "is_active": row.is_active}


@router.post("/endpoints/{endpoint_id}/activate")
def activate_endpoint(
    endpoint_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> dict:
    enforce_csrf(request)
    row = service.activate(db, _get(db, endpoint_id))
    return {"id": str(row.id), "is_active": row.is_active}


@router.delete("/endpoints/{endpoint_id}")
def delete_endpoint(
    endpoint_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> dict:
    enforce_csrf(request)
    row = _get(db, endpoint_id)
    name = row.name
    db.delete(row)
    db.commit()
    return {"detail": f"Removed {name}"}
