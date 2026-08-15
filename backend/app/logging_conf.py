"""Structured JSON logging via structlog. Never log account numbers, tokens,
transaction descriptions, or prompts containing sensitive data."""

import logging
import sys

import structlog

_SENSITIVE_KEYS = {"password", "token", "secret", "description", "prompt", "account_number", "cookies"}


def _redact(_logger, _method, event_dict: dict) -> dict:
    for key in list(event_dict):
        lowered = str(key).lower()
        if lowered in _SENSITIVE_KEYS or lowered.endswith(("_token", "_secret", "_password")):
            event_dict[key] = "<redacted>"
    return event_dict


def configure_logging() -> None:
    import json

    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(serializer=lambda obj, **kw: json.dumps(obj, default=str)),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str = "pecunia"):
    return structlog.get_logger(name)
