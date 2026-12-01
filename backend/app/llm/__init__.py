from app.llm.client import (
    LlmUnavailableError,
    MockOllamaClient,
    OllamaClient,
    OpenAICompatibleClient,
    get_llm_client,
)
from app.llm.prompts import BRIEF_PROMPT_TEMPLATE, SYSTEM_PROMPT
from app.llm.service import (
    chat,
    compute_brief_bundle,
    conversation_messages,
    generate_financial_brief,
    household_conversations,
)
from app.llm.tools import (
    TOOL_DEFINITIONS,
    TOOL_REGISTRY,
    execute_tool,
    ollama_tool_definitions,
    resolve_date_range,
)

__all__ = [
    "BRIEF_PROMPT_TEMPLATE",
    "LlmUnavailableError",
    "MockOllamaClient",
    "OllamaClient",
    "OpenAICompatibleClient",
    "SYSTEM_PROMPT",
    "TOOL_DEFINITIONS",
    "TOOL_REGISTRY",
    "chat",
    "compute_brief_bundle",
    "conversation_messages",
    "execute_tool",
    "generate_financial_brief",
    "get_llm_client",
    "household_conversations",
    "ollama_tool_definitions",
    "resolve_date_range",
]
