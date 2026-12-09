"""Shared wire values for OpenAI-compatible completion protocols."""
import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from jiter import from_json

from app.core.llm.types import LLMTokenUsage
from app.core.tool.schema import LLMToolCall


def completion_endpoint(base_url: str, resource: str) -> str:
    endpoint = urlsplit(base_url.strip())
    if endpoint.scheme not in {"http", "https"} or not endpoint.netloc or endpoint.username or endpoint.password:
        raise ValueError("Invalid model API URL")
    path = endpoint.path.rstrip("/")
    for suffix in ("/chat/completions", "/responses", "/models"):
        if path.endswith(suffix):
            path = path[:-len(suffix)]
            break
    if not path.endswith("/v1"):
        path += "/v1"
    return urlunsplit((endpoint.scheme, endpoint.netloc, path + "/" + resource, endpoint.query, ""))


def parse_tool_call(item: dict[str, Any]) -> LLMToolCall:
    call_id, name = item.get("call_id"), item.get("name")
    raw = item.get("arguments", "")
    arguments = json.loads(raw)
    if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name:
        raise ValueError("Model tool call is missing an ID or name")
    if not isinstance(arguments, dict):
        raise ValueError("Model tool arguments must be a JSON object")
    return LLMToolCall(id=call_id, name=name, arguments=arguments, raw_arguments=raw)


def preview_tool_call(item: dict[str, Any]) -> LLMToolCall | None:
    if item.get("name") != "execute_command" or not item.get("call_id"):
        return None
    try:
        raw = item.get("arguments", "").encode()
        arguments = from_json(raw, partial_mode="trailing-strings")
        fields = from_json(raw, partial_mode=True)
    except ValueError:
        return None
    if not isinstance(arguments, dict):
        return None
    if not isinstance(fields, dict) or "explanation" not in fields:
        arguments.pop("explanation", None)
    return LLMToolCall(id=item["call_id"], name=item["name"], arguments=arguments)


def parse_token_usage(value: dict[str, Any] | None) -> LLMTokenUsage | None:
    if not value:
        return None
    details = value.get("input_tokens_details") or value.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens", 0) or 0
    input_tokens = value.get("input_tokens", value.get("prompt_tokens", 0)) or 0
    output_tokens = value.get("output_tokens", value.get("completion_tokens", 0)) or 0
    return LLMTokenUsage(input_tokens=max(0, input_tokens - cached), output_tokens=output_tokens,
                         cache_read_input_tokens=cached)
