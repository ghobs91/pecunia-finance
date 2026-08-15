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

log = get_logger("pecunia.llm.client")

MAX_TOOL_ITERATIONS = 6


class LlmUnavailableError(RuntimeError):
    """Ollama is not reachable or not configured."""


class MockOllamaClient:
    """Deterministic stand-in for tests and headless demos."""

    async def chat_with_tools(
        self,
        *,
        messages: list[dict],
        household_id,
        user_id,
        db,
        conversation_id=None,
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
    def __init__(self, base_url: str | None = None, model: str | None = None):
        self.base_url = (base_url or settings.ollama_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout = settings.ollama_timeout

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
    ) -> dict:
        """Run the model with tool access. Returns the final assistant message."""
        tool_defs = ollama_tool_definitions()
        history = [{"role": "system", "content": SYSTEM_PROMPT}, *messages]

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
                history.append(
                    {"role": "tool", "content": json.dumps(result, default=str)}
                )

        # Fall through after max iterations: ask the model to answer with what it has.
        response = await self._chat_once(history, None)
        return {
            "content": response.get("message", {}).get("content", ""),
            "tool_calls_made": [],
        }


def get_llm_client():
    if settings.llm_mock_mode:
        return MockOllamaClient()
    return OllamaClient()
