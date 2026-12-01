"""Schemas for configuring the analyst's model server."""

import uuid
from typing import Literal

from pydantic import BaseModel, Field

Provider = Literal["openai_compatible", "ollama"]


class EndpointCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    provider: Provider = "openai_compatible"
    base_url: str = Field(min_length=8, max_length=300)
    model: str = Field(min_length=1, max_length=160)
    api_key: str | None = Field(default=None, max_length=400)
    temperature: float = Field(default=0.2, ge=0, le=2)
    timeout_seconds: int = Field(default=120, ge=10, le=600)
    activate: bool = True


class EndpointUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    provider: Provider | None = None
    base_url: str | None = Field(default=None, min_length=8, max_length=300)
    model: str | None = Field(default=None, min_length=1, max_length=160)
    api_key: str | None = Field(default=None, max_length=400)
    temperature: float | None = Field(default=None, ge=0, le=2)
    timeout_seconds: int | None = Field(default=None, ge=10, le=600)


class DiscoverRequest(BaseModel):
    provider: Provider = "openai_compatible"
    base_url: str = Field(min_length=8, max_length=300)
    api_key: str | None = Field(default=None, max_length=400)


class DiscoverResponse(BaseModel):
    base_url: str
    models: list[str]


class ProbeRequest(BaseModel):
    """Test a saved endpoint, or a draft that has not been saved yet."""

    endpoint_id: uuid.UUID | None = None
    provider: Provider | None = None
    base_url: str | None = Field(default=None, min_length=8, max_length=300)
    model: str | None = Field(default=None, min_length=1, max_length=160)
    api_key: str | None = Field(default=None, max_length=400)


class ProbeResponse(BaseModel):
    ok: bool
    latency_ms: int | None = None
    reply: str | None = None
    error: str | None = None
