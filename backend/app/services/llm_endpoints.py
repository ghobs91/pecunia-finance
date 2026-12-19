"""Configured model servers ("brains") for the financial analyst.

The analyst does not care whether the model lives in LM Studio, Ollama,
llama.cpp, vLLM, Jan, or Unsloth behind any of those: what matters is the wire
protocol. Two are supported.

* ``openai_compatible`` — anything that answers ``POST {base}/chat/completions``
  and lists models at ``GET {base}/models``. That covers LM Studio, llama.cpp's
  server, vLLM, Jan, LocalAI, and Unsloth (its models are served by one of
  those).
* ``ollama`` — Ollama's native API (``/api/chat``, ``/api/tags``), kept because
  it exposes tool calling for more models than its OpenAI shim does.

Rows live in ``llm_endpoint``; when none is active the environment defaults
(``OLLAMA_URL`` / ``OLLAMA_MODEL``) are used, so upgrades never break an
existing install.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx
from app.config import settings
from app.logging_conf import get_logger
from app.models.llm import LlmEndpoint
from app.security.encryption import decrypt_json, encrypt_json
from sqlalchemy import select
from sqlalchemy.orm import Session

log = get_logger("pecunia.llm.endpoints")

OPENAI_COMPATIBLE = "openai_compatible"
OLLAMA = "ollama"
PROVIDERS = (OPENAI_COMPATIBLE, OLLAMA)

#: Shown in the UI so nobody has to guess what to type.
PROVIDER_HINTS = {
    OPENAI_COMPATIBLE: "http://localhost:1234/v1",
    OLLAMA: "http://localhost:11434",
}

DEFAULT_TIMEOUT = 120


class LlmConfigError(RuntimeError):
    """A model server could not be reached or answered with nonsense."""


@dataclass(frozen=True)
class EndpointConfig:
    """Everything a client needs, whether it came from a row or the env."""

    provider: str
    base_url: str
    model: str
    api_key: str | None = None
    temperature: float = 0.2
    timeout_seconds: int = DEFAULT_TIMEOUT
    source: str = "database"  # "database" | "environment"

    def masked(self) -> dict:
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "temperature": self.temperature,
            "timeout_seconds": self.timeout_seconds,
            "source": self.source,
            "has_api_key": bool(self.api_key),
        }


def normalize_base_url(provider: str, raw: str) -> str:
    """Return the base URL the client will append paths to.

    People paste whatever their server printed on startup, so this is forgiving:
    ``http://localhost:1234``, ``http://localhost:1234/``, and
    ``http://localhost:1234/v1/`` all end up as ``http://localhost:1234/v1``.
    """
    url = (raw or "").strip().rstrip("/")
    if not url:
        raise LlmConfigError("Base URL is required")
    if not url.lower().startswith(("http://", "https://")):
        raise LlmConfigError("Base URL must start with http:// or https://")
    if provider == OLLAMA:
        for suffix in ("/v1", "/api"):
            if url.endswith(suffix):
                url = url[: -len(suffix)].rstrip("/")
        return url
    if not url.endswith("/v1"):
        url = f"{url}/v1"
    return url


def chat_url(config: EndpointConfig) -> str:
    if config.provider == OLLAMA:
        return f"{config.base_url}/api/chat"
    return f"{config.base_url}/chat/completions"


def models_url(provider: str, base_url: str) -> str:
    if provider == OLLAMA:
        return f"{base_url}/api/tags"
    return f"{base_url}/models"


def _headers(api_key: str | None) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def list_models(
    provider: str,
    base_url: str,
    *,
    api_key: str | None = None,
    timeout: float = 10.0,
) -> list[str]:
    """Ask a running server which models it has loaded/available.

    This is what makes "add a local model" one click: the model names come from
    the server instead of being typed from memory.
    """
    if provider not in PROVIDERS:
        raise LlmConfigError(f"Unknown provider: {provider}")
    url = models_url(provider, base_url)
    log.info("list_models_attempt", url=url, provider=provider)
    try:
        response = httpx.get(url, headers=_headers(api_key), timeout=timeout)
    except httpx.ConnectError as exc:
        # Almost always a loopback-bound server or the wrong port: the lookup runs
        # on the Pecunia host, so a browser on the LAN reaching the server proves
        # nothing about this call.
        log.warning("list_models_failed", url=url, error="connect")
        raise LlmConfigError(
            f"Nothing accepted a connection at {url} ({_host(url)}), and the lookup is made "
            "by the Pecunia server — not by your browser or phone. Check that the model "
            "server is running, that the port is the one its own log line printed, and that "
            "it listens on 0.0.0.0 rather than 127.0.0.1. From the Pecunia machine, run: "
            f"curl {url}"
        ) from exc
    except httpx.TimeoutException as exc:
        log.warning("list_models_failed", url=url, error="timeout")
        raise LlmConfigError(
            f"{url} did not answer within {timeout:.0f}s. The host is routable but silent: "
            "usually a firewall, a VPN-only address, or the server still loading the model."
        ) from exc
    except httpx.HTTPError as exc:
        log.warning("list_models_failed", url=url, error=exc.__class__.__name__)
        raise LlmConfigError(
            f"Could not reach {url} ({exc.__class__.__name__}). Is the model server running?"
        ) from exc

    if response.status_code == 401:
        detail = _error_detail(response)
        log.warning("list_models_failed", url=url, error="401")
        raise LlmConfigError(
            f"{url} requires an API key (HTTP 401{': ' + detail if detail else ''}). "
            "Create one in the model server's own settings (Unsloth Studio: Settings → "
            "API keys), paste it into \"API key\" below, and try again."
        )
    if response.status_code >= 400:
        log.warning("list_models_failed", url=url, error=response.status_code)
        raise LlmConfigError(
            f"{url} answered HTTP {response.status_code}. That port may be serving the web UI "
            "instead of the OpenAI-compatible API, which usually lives at /v1 on another port."
        )

    try:
        payload = response.json()
    except ValueError as exc:
        log.warning("list_models_failed", url=url, error="not-json")
        raise LlmConfigError(f"{url} did not return JSON — is this the API port?") from exc

    if isinstance(payload, list):
        payload = {"data": payload}
    if not isinstance(payload, dict):
        raise LlmConfigError(f"{url} returned {type(payload).__name__}, not a model list.")

    names: list[str] = []
    for item in payload.get("data") or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and item.get("id"):
            names.append(str(item["id"]))
    for item in payload.get("models") or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict):
            name = item.get("name") or item.get("model") or item.get("id")
            if name:
                names.append(str(name))
    log.info("list_models_ok", url=url, models=len(names))
    # Keep order, drop duplicates (Ollama lists both `name` and `model`).
    return list(dict.fromkeys(names))


def _error_detail(response: httpx.Response) -> str:
    """The server's own words (``{"error": {"message": "Not authenticated"}}``)."""
    try:
        payload = response.json()
    except ValueError:
        return ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str):
            return error
        for key in ("detail", "message"):
            if payload.get(key):
                return str(payload[key])
    return ""


def _host(url: str) -> str:
    """`http://192.168.1.220:8889/v1/models` → `host 192.168.1.220:8889`."""
    parsed = httpx.URL(url)
    host = parsed.host or "?"
    return f"host {host}:{parsed.port}" if parsed.port else f"host {host}"


def probe(
    config: EndpointConfig,
    *,
    prompt: str = "In one short sentence, say what you are.",
    timeout: float | None = None,
) -> dict:
    """Send one tiny prompt and report latency + reply, or the failure."""
    url = chat_url(config)
    payload = {
        "model": config.model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    if config.provider == OLLAMA:
        payload["options"] = {"num_predict": 48}
        payload["tools"] = []
    else:
        payload["max_tokens"] = 48
        payload["temperature"] = 0.0

    started = time.perf_counter()
    try:
        response = httpx.post(
            url,
            json=payload,
            headers=_headers(config.api_key),
            timeout=timeout or min(config.timeout_seconds, 60),
        )
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "latency_ms": None,
            "reply": None,
            "error": f"Could not reach {url} ({exc.__class__.__name__}). "
            "Is the model server running?",
        }
    latency_ms = int((time.perf_counter() - started) * 1000)

    if response.status_code >= 400:
        detail = " ".join((response.text or "").split())[:300]
        hint = ""
        if response.status_code == 404:
            hint = f" Is the model '{config.model}' loaded on that server?"
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "reply": None,
            "error": f"HTTP {response.status_code}: {detail or 'no detail'}.{hint}".strip(),
        }

    try:
        payload = response.json()
    except ValueError:
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "reply": None,
            "error": "The server replied but not with JSON.",
        }

    reply = extract_reply(config.provider, payload)
    return {"ok": True, "latency_ms": latency_ms, "reply": reply, "error": None}


def extract_reply(provider: str, payload: dict) -> str:
    if provider == OLLAMA:
        message = payload.get("message") or {}
        return str(message.get("content") or "").strip()
    choices = payload.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    return str(message.get("content") or "").strip()


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def all_endpoints(db: Session) -> list[LlmEndpoint]:
    return list(
        db.scalars(
            select(LlmEndpoint).order_by(LlmEndpoint.is_active.desc(), LlmEndpoint.name)
        ).all()
    )


def active_endpoint(db: Session) -> LlmEndpoint | None:
    return db.scalars(
        select(LlmEndpoint).where(LlmEndpoint.is_active.is_(True)).limit(1)
    ).first()


def endpoint_config(row: LlmEndpoint) -> EndpointConfig:
    api_key = None
    if row.api_key_encrypted:
        try:
            api_key = decrypt_json(row.api_key_encrypted).get("api_key")
        except Exception:  # noqa: BLE001 - a bad key must not break the page
            api_key = None
    return EndpointConfig(
        provider=row.provider,
        base_url=row.base_url,
        model=row.model,
        api_key=api_key,
        temperature=row.temperature,
        timeout_seconds=row.timeout_seconds,
        source="database",
    )


def env_config() -> EndpointConfig:
    return EndpointConfig(
        provider=OLLAMA,
        base_url=normalize_base_url(OLLAMA, settings.ollama_url),
        model=settings.ollama_model,
        api_key=None,
        temperature=0.2,
        timeout_seconds=int(settings.ollama_timeout),
        source="environment",
    )


def resolve_config(db: Session | None) -> EndpointConfig:
    """The model the analyst should talk to: the active row, else the env."""
    if db is not None:
        row = active_endpoint(db)
        if row is not None:
            return endpoint_config(row)
    return env_config()


def activate(db: Session, endpoint: LlmEndpoint) -> LlmEndpoint:
    for other in db.scalars(select(LlmEndpoint)).all():
        other.is_active = other.id == endpoint.id
    db.commit()
    db.refresh(endpoint)
    return endpoint


def store_api_key(api_key: str | None) -> str | None:
    if not api_key:
        return None
    return encrypt_json({"api_key": api_key})


def upsert_fields(payload: dict, provider: str) -> dict:
    """Normalize the parts of a create/update payload that touch the wire shape."""
    fields: dict = {}
    if "provider" in payload:
        if payload["provider"] not in PROVIDERS:
            raise LlmConfigError(f"Unknown provider: {payload['provider']}")
        fields["provider"] = payload["provider"]
    if "base_url" in payload:
        fields["base_url"] = normalize_base_url(provider, payload["base_url"])
    return fields


def describe(db: Session | None) -> dict:
    """What the settings page needs: the active model plus what else is saved."""
    rows = all_endpoints(db) if db is not None else []
    active = next((r for r in rows if r.is_active), None)
    config = endpoint_config(active) if active else env_config()
    return {
        "mock_mode": bool(settings.llm_mock_mode),
        "active": None
        if active is None
        else {"id": str(active.id), "name": active.name, **config.masked()},
        "config": config.masked(),
        "endpoints": [
            {
                "id": str(row.id),
                "name": row.name,
                "provider": row.provider,
                "base_url": row.base_url,
                "model": row.model,
                "temperature": row.temperature,
                "timeout_seconds": row.timeout_seconds,
                "is_active": row.is_active,
                "has_api_key": bool(row.api_key_encrypted),
            }
            for row in rows
        ],
        "providers": [
            {"id": OPENAI_COMPATIBLE, "label": "OpenAI-compatible (LM Studio, llama.cpp, vLLM, Unsloth)", "hint": PROVIDER_HINTS[OPENAI_COMPATIBLE]},
            {"id": OLLAMA, "label": "Ollama (native API)", "hint": PROVIDER_HINTS[OLLAMA]},
        ],
        "env_default": env_config().masked(),
    }
