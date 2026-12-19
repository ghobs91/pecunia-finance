"""Model-server configuration: discovery, activation, and the analyst's client."""

import httpx
import pytest

from app.llm.client import OpenAICompatibleClient
from app.models.llm import LlmEndpoint
from app.services import llm_endpoints as service
from app.tests.helpers import csrf_headers, register_bootstrap

OLLAMA_TAGS = {"models": [{"name": "qwen2.5:0.5b", "model": "qwen2.5:0.5b"}]}
OPENAI_MODELS = {"object": "list", "data": [{"id": "qwen2.5-7b-instruct"}, {"id": "llama-3.2-3b"}]}
# Verbatim ids from a real Unsloth Studio GET /v1/models (server on this machine).
# Ids contain slashes and a colon, and unloaded models are listed too.
UNSLOTH_MODELS = {
    "object": "list",
    "data": [
        {"id": "unsloth/Qwen4-35B-A3B-MLX-4bit", "object": "model", "owned_by": "unsloth-studio", "status": {"value": "loaded"}},
        {"id": "ollama/qwen2.5:3b", "object": "model", "owned_by": "unsloth-studio", "status": {"value": "unloaded"}},
        {"id": "ollama/qwen2.5:0.5b", "object": "model", "owned_by": "unsloth-studio", "status": {"value": "unloaded"}},
    ],
}


def _fake_get(payload, status=200):
    def handler(url, **kwargs):
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))

    return handler


# ---------------------------------------------------------------------------
# URL handling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "raw", "expected"),
    [
        ("openai_compatible", "http://localhost:1234", "http://localhost:1234/v1"),
        ("openai_compatible", "http://localhost:1234/", "http://localhost:1234/v1"),
        ("openai_compatible", "http://localhost:1234/v1", "http://localhost:1234/v1"),
        ("openai_compatible", "http://localhost:1234/v1/", "http://localhost:1234/v1"),
        ("ollama", "http://localhost:11434", "http://localhost:11434"),
        ("ollama", "http://localhost:11434/v1", "http://localhost:11434"),
        ("ollama", "http://localhost:11434/api", "http://localhost:11434"),
    ],
)
def test_normalize_base_url(provider, raw, expected):
    assert service.normalize_base_url(provider, raw) == expected


def test_normalize_base_url_rejects_nonsense():
    with pytest.raises(service.LlmConfigError, match="http"):
        service.normalize_base_url("openai_compatible", "localhost:1234")


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_discover_models_openai_compatible(client, monkeypatch):
    owner = register_bootstrap(client)
    monkeypatch.setattr(service.httpx, "get", _fake_get(OPENAI_MODELS))

    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://localhost:1234"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["models"] == ["qwen2.5-7b-instruct", "llama-3.2-3b"]
    assert body["base_url"] == "http://localhost:1234/v1"


def test_discover_models_ollama_native(client, monkeypatch):
    owner = register_bootstrap(client)
    monkeypatch.setattr(service.httpx, "get", _fake_get(OLLAMA_TAGS))

    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "ollama", "base_url": "http://localhost:11434/v1"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 200
    # Ollama lists the same model twice (name + model); it must appear once.
    assert resp.json()["models"] == ["qwen2.5:0.5b"]


def test_discover_models_explains_an_unreachable_server(client, monkeypatch):
    owner = register_bootstrap(client)

    def boom(url, **kwargs):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(service.httpx, "get", boom)
    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://192.168.1.220:8889/v1"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    # The lookup runs on the server, so a browser reaching the server proves nothing.
    assert "made by the Pecunia server" in detail
    assert "0.0.0.0" in detail and "127.0.0.1" in detail
    assert "curl http://192.168.1.220:8889/v1/models" in detail
    assert "host 192.168.1.220:8889" in detail


def test_discover_models_distinguishes_a_timeout(client, monkeypatch):
    owner = register_bootstrap(client)

    def slow(url, **kwargs):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(service.httpx, "get", slow)
    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://10.0.0.5:1234"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "did not answer within 10s" in detail
    assert "firewall" in detail


def test_discover_models_lists_unsloth_studio_ids(client, monkeypatch):
    """Unsloth's real payload lists `unsloth/<repo>` and `ollama/<tag>` ids."""
    owner = register_bootstrap(client)
    monkeypatch.setattr(service.httpx, "get", _fake_get(UNSLOTH_MODELS))

    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://host.docker.internal:8889/v1"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 200
    assert resp.json()["models"] == [
        "unsloth/Qwen4-35B-A3B-MLX-4bit",
        "ollama/qwen2.5:3b",
        "ollama/qwen2.5:0.5b",
    ]


def test_discover_models_asks_for_a_key_and_quotes_the_server(client, monkeypatch):
    owner = register_bootstrap(client)
    monkeypatch.setattr(
        service.httpx,
        "get",
        _fake_get(
            {"error": {"message": "Not authenticated", "type": "authentication_error"}},
            status=401,
        ),
    )

    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://host.docker.internal:8889/v1"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "requires an API key" in detail
    assert "Not authenticated" in detail
    assert "API keys" in detail


def test_discover_models_calls_out_a_web_ui_port(client, monkeypatch):
    owner = register_bootstrap(client)
    monkeypatch.setattr(service.httpx, "get", _fake_get({"error": "not found"}, status=404))

    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://localhost:8889"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 400
    assert "HTTP 404" in resp.json()["detail"]
    assert "web UI" in resp.json()["detail"]


def test_discover_models_accepts_a_bare_list(client, monkeypatch):
    owner = register_bootstrap(client)
    monkeypatch.setattr(service.httpx, "get", _fake_get(["unsloth/Qwen3-35B-A3B-GGUF"]))

    resp = client.post(
        "/api/llm/discover-models",
        json={"provider": "openai_compatible", "base_url": "http://localhost:8889/v1"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 200
    assert resp.json()["models"] == ["unsloth/Qwen3-35B-A3B-GGUF"]


# ---------------------------------------------------------------------------
# Save / activate / delete
# ---------------------------------------------------------------------------


def test_saved_endpoint_becomes_the_active_model(client, db):
    owner = register_bootstrap(client)
    created = client.post(
        "/api/llm/endpoints",
        json={
            "name": "LM Studio",
            "provider": "openai_compatible",
            "base_url": "http://localhost:1234",
            "model": "qwen2.5-7b-instruct",
        },
        headers=csrf_headers(client, owner),
    )
    assert created.status_code == 201
    assert created.json()["is_active"] is True

    settings_body = client.get("/api/llm/settings").json()
    assert settings_body["active"]["name"] == "LM Studio"
    assert settings_body["config"]["base_url"] == "http://localhost:1234/v1"
    assert settings_body["config"]["source"] == "database"
    # The env default is still reported, so the page can explain the fallback.
    assert settings_body["env_default"]["source"] == "environment"


def test_only_one_endpoint_is_active_at_a_time(client, db):
    owner = register_bootstrap(client)
    headers = csrf_headers(client, owner)
    first = client.post(
        "/api/llm/endpoints",
        json={"name": "A", "base_url": "http://localhost:1234", "model": "m-a"},
        headers=headers,
    ).json()
    second = client.post(
        "/api/llm/endpoints",
        json={"name": "B", "base_url": "http://localhost:5678", "model": "m-b"},
        headers=headers,
    ).json()
    assert second["is_active"] is True

    client.post(f"/api/llm/endpoints/{first['id']}/activate", headers=headers)
    rows = {row.name: row.is_active for row in db.query(LlmEndpoint).all()}
    assert rows == {"A": True, "B": False}


def test_endpoint_can_be_edited_and_removed(client):
    owner = register_bootstrap(client)
    headers = csrf_headers(client, owner)
    created = client.post(
        "/api/llm/endpoints",
        json={"name": "Local", "base_url": "http://localhost:1234", "model": "old-model"},
        headers=headers,
    ).json()

    patched = client.patch(
        f"/api/llm/endpoints/{created['id']}",
        json={"model": "new-model", "base_url": "http://localhost:9999/v1"},
        headers=headers,
    )
    assert patched.status_code == 200
    settings_body = client.get("/api/llm/settings").json()
    assert settings_body["endpoints"][0]["model"] == "new-model"
    assert settings_body["endpoints"][0]["base_url"] == "http://localhost:9999/v1"

    assert client.delete(f"/api/llm/endpoints/{created['id']}", headers=headers).status_code == 200
    assert client.get("/api/llm/settings").json()["endpoints"] == []


def test_unknown_endpoint_is_404(client):
    owner = register_bootstrap(client)
    headers = csrf_headers(client, owner)
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/api/llm/endpoints/{missing}/activate", headers=headers).status_code == 404
    assert client.delete(f"/api/llm/endpoints/{missing}", headers=headers).status_code == 404


def test_api_key_is_stored_encrypted_and_never_returned(client, db):
    owner = register_bootstrap(client)
    client.post(
        "/api/llm/endpoints",
        json={
            "name": "Remote",
            "base_url": "http://gpu-box.lan:8000",
            "model": "llama-3.1-8b",
            "api_key": "sk-secret-value",
        },
        headers=csrf_headers(client, owner),
    )
    row = db.query(LlmEndpoint).one()
    assert row.api_key_encrypted and "sk-secret-value" not in row.api_key_encrypted
    body = client.get("/api/llm/settings").text
    assert "sk-secret-value" not in body
    assert client.get("/api/llm/settings").json()["endpoints"][0]["has_api_key"] is True
    assert service.endpoint_config(row).api_key == "sk-secret-value"


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------


def test_members_cannot_change_the_model_but_can_see_it(client):
    owner = register_bootstrap(client)
    # An authenticated invite lands in the OWNER's household as a viewer, which
    # is exactly the role that must be able to see the model but not pick it.
    invite = client.post(
        "/api/auth/register",
        json={
            "email": "viewer@example.com",
            "password": "viewer-password-123",
            "display_name": "Viewer",
            "role": "viewer",
        },
        headers=csrf_headers(client, owner),
    )
    assert invite.status_code == 201
    client.post("/api/auth/logout", headers=csrf_headers(client, owner))
    login = client.post(
        "/api/auth/login",
        json={"email": "viewer@example.com", "password": "viewer-password-123"},
    ).json()

    assert client.get("/api/llm/settings").status_code == 200
    resp = client.post(
        "/api/llm/endpoints",
        json={"name": "X", "base_url": "http://localhost:1234", "model": "m"},
        headers=csrf_headers(client, login),
    )
    assert resp.status_code == 403


def test_writes_require_csrf(client):
    register_bootstrap(client)
    resp = client.post(
        "/api/llm/endpoints",
        json={"name": "X", "base_url": "http://localhost:1234", "model": "m"},
    )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Testing a connection
# ---------------------------------------------------------------------------


def test_probe_reports_success_and_latency(client, monkeypatch):
    owner = register_bootstrap(client)

    def fake_post(url, **kwargs):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "I am a local model."}}]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(service.httpx, "post", fake_post)
    resp = client.post(
        "/api/llm/test",
        json={"provider": "openai_compatible", "base_url": "http://localhost:1234", "model": "m"},
        headers=csrf_headers(client, owner),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["reply"] == "I am a local model."
    assert isinstance(body["latency_ms"], int)


def test_probe_explains_a_missing_model(client, monkeypatch):
    owner = register_bootstrap(client)

    def fake_post(url, **kwargs):
        return httpx.Response(
            404, text='{"error":"model not found"}', request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(service.httpx, "post", fake_post)
    body = client.post(
        "/api/llm/test",
        json={"provider": "openai_compatible", "base_url": "http://localhost:1234", "model": "nope"},
        headers=csrf_headers(client, owner),
    ).json()
    assert body["ok"] is False
    assert "Is the model 'nope' loaded on that server?" in body["error"]


# ---------------------------------------------------------------------------
# The analyst's client
# ---------------------------------------------------------------------------


def test_openai_client_runs_a_tool_call_then_answers(seeded_db, monkeypatch):
    db = seeded_db
    calls: list[dict] = []
    responses = [
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "get_household_overview",
                                    "arguments": "{}",
                                },
                            }
                        ],
                    }
                }
            ]
        },
        {"choices": [{"message": {"role": "assistant", "content": "Here is your answer."}}]},
    ]

    async def fake_chat_once(messages, tools):
        calls.append({"messages": messages, "tools": tools})
        return responses[min(len(calls) - 1, 1)]

    config = service.EndpointConfig(
        provider="openai_compatible", base_url="http://localhost:1234/v1", model="m"
    )
    llm = OpenAICompatibleClient(config)
    monkeypatch.setattr(llm, "_chat_once", fake_chat_once)

    import asyncio

    from app.models.entities import User

    user = db.query(User).filter(User.role == "owner").first()
    result = asyncio.run(
        llm.chat_with_tools(
            messages=[{"role": "user", "content": "How much did I spend?"}],
            household_id=user.household_id,
            user_id=user.id,
            db=db,
        )
    )

    assert result["content"] == "Here is your answer."
    assert calls[0]["tools"], "tool definitions must be offered on the first turn"
    # The tool result came back as a `tool` message carrying the call id.
    tool_messages = [m for m in calls[1]["messages"] if m.get("role") == "tool"]
    assert tool_messages and tool_messages[0]["tool_call_id"] == "call_1"


def test_openai_client_sends_tool_choice_auto():
    captured: dict = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["payload"] = json
            captured["headers"] = headers
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}}]},
                request=httpx.Request("POST", url),
            )

    config = service.EndpointConfig(
        provider="openai_compatible",
        base_url="http://localhost:1234/v1",
        model="m",
        api_key="k",
    )
    llm = OpenAICompatibleClient(config)

    import asyncio

    import app.llm.client as client_module

    original = client_module.httpx.AsyncClient
    client_module.httpx.AsyncClient = FakeAsyncClient
    try:
        asyncio.run(llm._chat_once([{"role": "user", "content": "hi"}], [{"type": "function"}]))
    finally:
        client_module.httpx.AsyncClient = original

    assert captured["url"] == "http://localhost:1234/v1/chat/completions"
    assert captured["payload"]["tool_choice"] == "auto"
    assert captured["headers"]["Authorization"] == "Bearer k"


def test_openai_client_disables_thinking_and_retries_an_empty_answer(monkeypatch):
    """A thinking model that spends its whole budget on reasoning returns empty."""
    import asyncio

    import app.llm.client as client_module

    payloads: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, **kwargs):
            payloads.append(kwargs.get("json"))
            if len(payloads) == 1:
                body = {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
            else:
                body = {"choices": [{"message": {"content": "answer"}, "finish_reason": "stop"}]}
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    config = service.EndpointConfig(
        provider="openai_compatible", base_url="http://localhost:1234/v1", model="m"
    )
    llm = OpenAICompatibleClient(config)
    monkeypatch.setattr(client_module.httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(client_module.settings, "llm_enable_thinking", False)

    result = asyncio.run(llm._chat_once([{"role": "user", "content": "hi"}], None))
    assert result["choices"][0]["message"]["content"] == ""
    assert payloads[0]["chat_template_kwargs"] == {"enable_thinking": False}

    payloads.clear()
    result = asyncio.run(
        llm.chat_with_tools(
            messages=[{"role": "user", "content": "hi"}],
            household_id=None,
            user_id=None,
            db=None,
        )
    )
    assert result["content"] == "answer"
    assert len(payloads) == 2  # empty answer, then the no-reasoning retry
    assert payloads[-1]["max_tokens"] > payloads[-2]["max_tokens"]
