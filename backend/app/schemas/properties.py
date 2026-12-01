"""Property, mortgage-link, and RealtyAPI credential schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class PropertyCreate(BaseModel):
    name: str = Field(default="Home", min_length=1, max_length=120)
    address_line1: str = Field(min_length=1, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=1, max_length=120)
    state: str = Field(min_length=1, max_length=32)
    postal_code: str = Field(min_length=1, max_length=16)
    country: str = Field(default="US", min_length=2, max_length=2)
    apn: str | None = Field(default=None, max_length=64)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    mortgage_account_id: UUID | None = None
    # Optional manual value. When omitted and RealtyAPI is configured, the create
    # call tries an AVM lookup; a provider failure does not block the create.
    market_value: float | None = Field(default=None, ge=0)
    refresh: bool = True


class PropertyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address_line1: str | None = Field(default=None, min_length=1, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, min_length=1, max_length=120)
    state: str | None = Field(default=None, min_length=1, max_length=32)
    postal_code: str | None = Field(default=None, min_length=1, max_length=16)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    apn: str | None = Field(default=None, max_length=64)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    # Send null explicitly to unlink the mortgage.
    mortgage_account_id: UUID | None = None
    market_value: float | None = Field(default=None, ge=0)
    refresh: bool = False


class PropertyOut(BaseModel):
    id: UUID
    name: str
    address: str
    address_line1: str
    address_line2: str | None
    city: str
    state: str
    postal_code: str
    country: str
    apn: str | None
    latitude: float | None
    longitude: float | None
    market_value: float | None
    market_value_source: str | None
    market_value_as_of: date | None
    mortgage_account_id: UUID | None
    mortgage_account_name: str | None
    mortgage_balance: float | None
    equity: float | None
    last_synced_at: datetime | None
    last_sync_error: str | None
    created_at: datetime
    updated_at: datetime


class PropertyValuationOut(ORMModel):
    as_of_date: date
    market_value: float
    source: str


class RealtyConfigIn(BaseModel):
    """RealtyAPI key for one household.

    A single key (``x-realtyapi-key``) covers every portal subdomain. Empty
    strings clear stored values; there are no other credentials to store.
    """

    api_key: str | None = Field(default=None, max_length=200)
    zillow_base_url: str | None = Field(default=None, max_length=300)
    redfin_base_url: str | None = Field(default=None, max_length=300)


class RealtyConfigOut(BaseModel):
    configured: bool
    api_key_present: bool
    zillow_base_url: str
    redfin_base_url: str
    # Mirrors the credential check the client performs; never the secret.
    usable_for_valuation: bool


class RealtyProviderCheckOut(BaseModel):
    provider: str
    path: str
    ok: bool
    status_code: int | None = None
    message: str | None = None


class RealtyCheckOut(BaseModel):
    key_ok: bool
    providers: list[RealtyProviderCheckOut]
    summary: str
