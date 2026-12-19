"""Ollama HTTP client with a bounded tool-calling loop.

The client only talks to the configured local Ollama instance. Tool
execution happens server-side through the restricted gateway — the model
never receives credentials, database access, or arbitrary HTTP.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.config import settings
from app.llm.prompts import SYSTEM_PROMPT
from app.llm.tools import execute_tool, ollama_tool_definitions
from app.logging_conf import get_logger
from app.services.llm_endpoints import (
    OLLAMA,
    EndpointConfig,
    chat_url,
    env_config,
    resolve_config,
)

log = get_logger("pecunia.llm.client")

# Reasoning models can spend thousands of tokens before answering, and an
# unbounded completion is what makes a local endpoint look "hung". A cap keeps
# the request finite; the OpenAI-compatible servers all accept this field.
MAX_OUTPUT_TOKENS = 2048


def _system_prompt(system_extra: str) -> str:
    return f"{SYSTEM_PROMPT}\n{system_extra}".strip() if system_extra else SYSTEM_PROMPT


MAX_TOOL_ITERATIONS = 6


class LlmUnavailableError(RuntimeError):
    """Ollama is not reachable or not configured."""


class MockOllamaClient:
    """Deterministic stand-in for tests and headless demos."""

    mock = True

    async def complete(self, *, system: str, prompt: str, max_tokens: int = 1024) -> str:
        # There is no model behind the mock, so it answers with an empty result
        # rather than inventing categories. Callers are expected to check
        # `settings.llm_mock_mode` and tell the user instead of showing this as
        # "no suggestions found".
        return '{"suggestions": []}'

    async def chat_with_tools(
        self,
        *,
        messages: list[dict],
        household_id,
        user_id,
        db,
        conversation_id=None,
        system_extra: str = "",
    ) -> dict:
        last = messages[-1]["content"] if messages else ""
        return {
            "content": (
                "[mock-llm] I received your question. Note: the LLM is in mock mode; "
                "deterministic analytics remain available through the dashboard. "
                f"Your message was: {last[:80]}"
            ),
            "tool_calls_made": [],
        }


class OllamaClient:
    """Ollama's native API. Kept because it exposes tool calling for more
    models than Ollama's own OpenAI shim does."""

    def __init__(self, config: EndpointConfig | None = None):
        config = config or env_config()
        self.base_url = config.base_url.rstrip("/")
        self.model = config.model
        self.timeout = config.timeout_seconds

    async def _chat_once(self, messages: list[dict], tools: list[dict] | None) -> dict:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError as exc:
            raise LlmUnavailableError(f"Ollama unreachable at {self.base_url}: {exc}") from exc

    async def chat_with_tools(
        self,
        *,
        messages: list[dict],
        household_id,
        user_id,
        db,
        conversation_id=None,
        system_extra: str = "",
    ) -> dict:
        """Run the model with tool access. Returns the final assistant message."""
        tool_defs = ollama_tool_definitions()
        history = [{"role": "system", "content": _system_prompt(system_extra)}, *messages]

        for _ in range(MAX_TOOL_ITERATIONS):
            response = await self._chat_once(history, tool_defs)
            message = response.get("message", {})
            tool_calls = message.get("tool_calls") or []

            if not tool_calls:
                return {
                    "content": message.get("content", ""),
                    "tool_calls_made": [],
                }

            history.append(message)
            made: list[str] = []
            for call in tool_calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                try:
                    arguments = fn.get("arguments", {})
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                result = execute_tool(
                    db,
                    tool_name=name,
                    arguments=arguments,
                    household_id=household_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                )
                made.append(name)
                history.append({"role": "tool", "content": json.dumps(result, default=str)})

        # Fall through after max iterations: ask the model to answer with what it has.
        response = await self._chat_once(history, None)
        return {
            "content": response.get("message", {}).get("content", ""),
            "tool_calls_made": [],
        }

    async def complete(self, *, system: str, prompt: str, max_tokens: int = 1024) -> str:
        """One-shot answer with no tools — for tasks whose whole input is the prompt."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            # Greedy decoding: this task is a lookup, not a piece of writing, and
            # sampling is what makes a small model wander off the category list.
            "options": {"temperature": 0, "num_predict": max_tokens},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
                resp.raise_for_status()
                return resp.json().get("message", {}).get("content", "") or ""
        except httpx.HTTPError as exc:
            raise LlmUnavailableError(f"Ollama unreachable at {self.base_url}: {exc}") from exc


class OpenAICompatibleClient:
    """Any server that speaks OpenAI's chat-completions API.

    That is LM Studio, llama.cpp's `server`, vLLM, Jan, LocalAI — and Unsloth,
    whose models are served through one of those. Tool definitions are already
    in OpenAI's `{"type": "function", ...}` shape, so the analyst's tool belt
    works unchanged.
    """

    def __init__(self, config: EndpointConfig):
        self.config = config
        self.base_url = config.base_url.rstrip("/")
        self.model = config.model
        self.timeout = config.timeout_seconds
        self.temperature = config.temperature

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    async def _chat_once(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        *,
        disable_thinking: bool | None = None,
        max_tokens: int | None = None,
    ) -> dict:
        thinking_off = (
            not settings.llm_enable_thinking if disable_thinking is None else disable_thinking
        )
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "temperature": self.temperature,
            "max_tokens": max_tokens or MAX_OUTPUT_TOKENS,
        }
        # llama.cpp / Unsloth honour this; other OpenAI-compatible servers ignore
        # unknown fields. Without it a thinking model can spend the whole output
        # budget on reasoning and return an empty answer.
        if thinking_off:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        url = chat_url(self.config)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload, headers=self._headers())
                if resp.status_code >= 400:
                    detail = " ".join((resp.text or "").split())[:300]
                    raise LlmUnavailableError(f"{url} answered HTTP {resp.status_code}: {detail}")
                return resp.json()
        except httpx.HTTPError as exc:
            raise LlmUnavailableError(f"No model server at {url}: {exc}") from exc

    async def chat_with_tools(
        self,
        *,
        messages: list[dict],
        household_id,
        user_id,
        db,
        conversation_id=None,
        system_extra: str = "",
    ) -> dict:
        tool_defs = ollama_tool_definitions()
        history = [{"role": "system", "content": _system_prompt(system_extra)}, *messages]

        for _ in range(MAX_TOOL_ITERATIONS):
            response = await self._chat_once(history, tool_defs)
            choices = response.get("choices") or []
            choice = choices[0] if choices else {}
            message = choice.get("message") or {}
            tool_calls = message.get("tool_calls") or []

            if not tool_calls:
                content = message.get("content") or ""
                # A thinking model can burn the whole budget on reasoning and
                # return nothing. Retry once without reasoning, with more room.
                if not content.strip() and choice.get("finish_reason") == "length":
                    response = await self._chat_once(
                        history,
                        tool_defs,
                        disable_thinking=True,
                        max_tokens=MAX_OUTPUT_TOKENS * 2,
                    )
                    choices = response.get("choices") or []
                    message = (choices[0].get("message") if choices else None) or {}
                return {"content": message.get("content") or "", "tool_calls_made": []}

            history.append(
                {
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )
            made: list[str] = []
            for call in tool_calls:
                fn = call.get("function") or {}
                name = fn.get("name", "")
                try:
                    arguments = fn.get("arguments") or {}
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                result = execute_tool(
                    db,
                    tool_name=name,
                    arguments=arguments,
                    household_id=household_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                )
                made.append(name)
                history.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or name,
                        "name": name,
                        "content": json.dumps(result, default=str),
                    }
                )

        response = await self._chat_once(history, None)
        choices = response.get("choices") or []
        message = (choices[0].get("message") if choices else None) or {}
        return {"content": message.get("content") or "", "tool_calls_made": []}

    async def complete(self, *, system: str, prompt: str, max_tokens: int = 1024) -> str:
        """One-shot answer with no tools — for tasks whose whole input is the prompt."""
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        response = await self._chat_once(messages, None, max_tokens=max_tokens)
        choices = response.get("choices") or []
        message = (choices[0].get("message") if choices else None) or {}
        content = message.get("content") or ""
        if not content.strip():
            # Same reasoning-model trap as chat: retry once with thinking off.
            response = await self._chat_once(
                messages, None, disable_thinking=True, max_tokens=max_tokens * 2
            )
            choices = response.get("choices") or []
            message = (choices[0].get("message") if choices else None) or {}
            content = message.get("content") or ""
        return content


def get_llm_client(db=None):
    """The configured model, or the deterministic stand-in when mocked.

    Resolution order: active `llm_endpoint` row, then OLLAMA_URL/OLLAMA_MODEL.
    """
    if settings.llm_mock_mode:
        return MockOllamaClient()
    config = resolve_config(db)
    if config.provider == OLLAMA:
        return OllamaClient(config)
    return OpenAICompatibleClient(config)
