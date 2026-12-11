"""OpenAI-compatible Chat Completions wire protocol."""
from collections.abc import Iterator
import json
from typing import Any

import httpx

from app.core.llm.providers.openai_protocol import completion_endpoint, parse_tool_call, preview_tool_call, parse_token_usage
from app.core.llm.retry import ModelHTTPError, ModelStreamError, ModelStreamInterrupted
from app.core.llm.types import LLMCompletionChunk, LLMCompletionRequest, LLMCompletionResponse
from app.core.tool.schema import LLMToolCall
from app.shared.schemas import ModelConfig


class OpenAIChatProvider:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def stream_complete(self, *, config: ModelConfig, request: LLMCompletionRequest) -> Iterator[LLMCompletionChunk]:
        url = completion_endpoint(config.base_url, "chat/completions")
        tools: dict[int, dict[str, Any]] = {}
        finished = None
        done = False
        usage = None
        with httpx.Client(timeout=config.timeout_seconds, transport=self._transport) as client:
            with client.stream("POST", url, headers={
                "Authorization": f"Bearer {config.api_key.get_secret_value()}", "Accept": "text/event-stream",
            }, json=self._payload(config, request)) as response:
                if not response.is_success:
                    raise ModelHTTPError(response)
                # Chat Completions uses single-line JSON data frames and an explicit DONE marker.
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        done = True
                        break
                    event = json.loads(data)
                    if not isinstance(event, dict):
                        raise ValueError("Invalid model streaming event")
                    if "error" in event:
                        raise ModelStreamError(event["error"])
                    usage = parse_token_usage(event.get("usage")) or usage
                    for choice in event.get("choices", []):
                        delta = choice.get("delta", {})
                        if delta.get("content"):
                            yield LLMCompletionChunk(delta=delta["content"])
                        if delta.get("reasoning_content"):
                            yield LLMCompletionChunk(thinking_delta=delta["reasoning_content"])
                        for item in delta.get("tool_calls", []):
                            block = tools.setdefault(item["index"], {"call_id": "", "name": "", "arguments": ""})
                            if item.get("id"):
                                block["call_id"] = item["id"]
                            function = item.get("function", {})
                            block["name"] += function.get("name", "")
                            block["arguments"] += function.get("arguments", "")
                            preview = preview_tool_call(block)
                            if preview is not None:
                                yield LLMCompletionChunk(tool_call_preview=preview)
                        finished = choice.get("finish_reason") or finished
        if not done or not finished:
            raise ModelStreamInterrupted("Chat Completions stream ended before completion")
        if finished not in {"stop", "tool_calls", "function_call"}:
            raise RuntimeError("Model API response was truncated or filtered")
        calls = [parse_tool_call(item) for item in tools.values()]
        if len({call.id for call in calls}) != len(calls):
            raise ValueError("Model API returned duplicate tool call IDs")
        if finished in {"tool_calls", "function_call"} and not calls:
            raise ValueError("Model API finished tool calling without a tool")
        # Some relays report stop even when they return valid tool calls. The parsed
        # calls are authoritative, after both the finish event and DONE were received.
        yield LLMCompletionChunk(tool_calls=calls, finish_reason="tool_use" if calls else "end_turn", usage=usage)

    def complete(self, *, config: ModelConfig, request: LLMCompletionRequest) -> LLMCompletionResponse:
        text, thinking = [], []
        calls: list[LLMToolCall] = []
        finish_reason = None
        usage = None
        for chunk in self.stream_complete(config=config, request=request):
            text.append(chunk.delta)
            thinking.append(chunk.thinking_delta)
            calls.extend(chunk.tool_calls)
            finish_reason = chunk.finish_reason or finish_reason
            usage = chunk.usage or usage
        return LLMCompletionResponse(text="".join(text), thinking="".join(thinking), tool_calls=calls,
                                     finish_reason=finish_reason, usage=usage)

    @staticmethod
    def _payload(config: ModelConfig, request: LLMCompletionRequest) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            value: dict[str, Any] = {"role": message.role, "content": message.content}
            if message.role == "tool":
                if not message.tool_call_id:
                    raise ValueError("Tool results require a call ID")
                value["tool_call_id"] = message.tool_call_id
            if message.tool_calls:
                value["tool_calls"] = [{"id": call.id, "type": "function", "function": {
                    "name": call.name, "arguments": json.dumps(call.arguments, ensure_ascii=False),
                }} for call in message.tool_calls]
            messages.append(value)
        payload: dict[str, Any] = {"model": config.model_name, "messages": messages, "stream": True,
                                   "stream_options": {"include_usage": True},
                                   "temperature": request.temperature if request.temperature is not None else config.temperature,
                                   "max_tokens": request.max_tokens if request.max_tokens is not None else config.max_tokens}
        if request.tools:
            payload["tools"] = [{"type": "function", "function": {
                "name": tool.name, "description": tool.description, "parameters": tool.input_schema,
            }} for tool in request.tools]
            choice = request.tool_choice
            payload["tool_choice"] = ({"type": "function", "function": {"name": choice.name}} if choice and choice.name
                                      else choice.mode if choice else "auto")
        if request.json_mode:
            payload["response_format"] = ({"type": "json_schema", "json_schema": {
                "name": "result", "schema": request.json_schema,
            }} if request.json_schema else {"type": "json_object"})
        return payload
