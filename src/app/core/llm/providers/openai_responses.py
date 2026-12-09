"""OpenAI-compatible Responses adapter, using the existing HTTP client library."""
from collections.abc import Iterator
import json
from typing import Any

import httpx

from app.core.llm.retry import ModelHTTPError, ModelStreamError, ModelStreamInterrupted
from app.core.llm.types import LLMCompletionChunk, LLMCompletionRequest, LLMCompletionResponse
from app.core.llm.providers.openai_protocol import completion_endpoint, parse_tool_call, preview_tool_call, parse_token_usage
from app.shared.schemas import ModelConfig


class OpenAIResponsesProvider:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def stream_complete(self, *, config: ModelConfig, request: LLMCompletionRequest) -> Iterator[LLMCompletionChunk]:
        tools: dict[int, dict[str, Any]] = {}
        usage = None
        completed = False
        url = completion_endpoint(config.base_url, "responses")
        # The loop owns retries. Closing this generator closes the response and cancels upstream I/O.
        with httpx.Client(timeout=config.timeout_seconds, transport=self._transport) as client:
            with client.stream("POST", url, headers={
                "Authorization": f"Bearer {config.api_key.get_secret_value()}",
                "Accept": "text/event-stream",
            }, json=self._payload(config, request)) as response:
                if not response.is_success:
                    raise ModelHTTPError(response)
                for event in self._events(response):
                    kind = event.get("type")
                    index = event.get("output_index", 0)
                    if kind in {"error", "response.failed", "response.incomplete"}:
                        raise ModelStreamError(event.get("error") or event.get("response", {}).get("error"))
                    if kind == "response.output_text.delta":
                        yield LLMCompletionChunk(delta=event.get("delta", ""))
                    elif kind == "response.reasoning_summary_text.delta":
                        yield LLMCompletionChunk(thinking_delta=event.get("delta", ""))
                    elif kind == "response.output_item.added":
                        item = event.get("item", {})
                        if item.get("type") == "function_call":
                            tools[index] = dict(item)
                    elif kind == "response.function_call_arguments.delta":
                        if index not in tools:
                            raise ValueError("Responses tool arguments arrived before the tool definition")
                        block = tools[index]
                        block["arguments"] = block.get("arguments", "") + event.get("delta", "")
                        preview = preview_tool_call(block)
                        if preview is not None:
                            yield LLMCompletionChunk(tool_call_preview=preview)
                    elif kind == "response.output_item.done":
                        item = event.get("item", {})
                        if item.get("type") == "function_call":
                            tools[index] = item
                    elif kind == "response.completed":
                        body = event.get("response", {})
                        if body.get("status") not in {None, "completed"}:
                            raise RuntimeError("Responses API response did not complete")
                        # Some adapters omit output in the completion event. Item-done events
                        # still contain the authoritative complete arguments in that case.
                        for output_index, item in enumerate(body.get("output", [])):
                            if item.get("type") == "function_call":
                                tools[output_index] = item
                        usage = parse_token_usage(body.get("usage"))
                        completed = True
                        break
        if not completed:
            raise ModelStreamInterrupted("Responses API stream ended before response.completed")
        calls = [parse_tool_call(item) for item in tools.values()]
        if len({call.id for call in calls}) != len(calls):
            raise ValueError("Responses API returned duplicate tool call IDs")
        yield LLMCompletionChunk(tool_calls=calls, finish_reason="tool_use" if calls else "end_turn", usage=usage)

    def complete(self, *, config: ModelConfig, request: LLMCompletionRequest) -> LLMCompletionResponse:
        text, thinking, calls = [], [], []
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
    def _events(response: httpx.Response) -> Iterator[dict[str, Any]]:
        data: list[str] = []
        for line in response.iter_lines():
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
            elif line == "" and data:
                raw = "\n".join(data)
                data.clear()
                if raw == "[DONE]":
                    return
                event = json.loads(raw)
                if not isinstance(event, dict):
                    raise ValueError("Invalid gateway streaming event")
                yield event

    @staticmethod
    def _payload(config: ModelConfig, request: LLMCompletionRequest) -> dict[str, Any]:
        inputs: list[dict[str, Any]] = []
        instructions = []
        for message in request.messages:
            if message.role == "system":
                instructions.append(message.content)
            elif message.role == "tool":
                if not message.tool_call_id:
                    raise ValueError("Tool results require a call ID")
                inputs.append({"type": "function_call_output", "call_id": message.tool_call_id, "output": message.content})
            else:
                if message.content:
                    inputs.append({"role": message.role, "content": message.content})
                for call in message.tool_calls:
                    inputs.append({"type": "function_call", "call_id": call.id, "name": call.name,
                                   "arguments": json.dumps(call.arguments, ensure_ascii=False)})
        payload: dict[str, Any] = {"model": config.model_name, "stream": True, "store": False,
                                   "input": inputs, "instructions": "\n\n".join(instructions),
                                   "max_output_tokens": request.max_tokens if request.max_tokens is not None else config.max_tokens}
        payload["temperature"] = request.temperature if request.temperature is not None else config.temperature
        if request.tools:
            payload["tools"] = [{"type": "function", "name": tool.name, "description": tool.description,
                                 "parameters": tool.input_schema} for tool in request.tools]
            choice = request.tool_choice
            payload["tool_choice"] = ({"type": "function", "name": choice.name} if choice and choice.name
                                      else choice.mode if choice else "auto")
        if request.json_mode:
            format_value = ({"type": "json_schema", "name": "result", "schema": request.json_schema}
                            if request.json_schema else {"type": "json_object"})
            payload["text"] = {"format": format_value}
        return payload
