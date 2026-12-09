"""Bounded retry policy for transient model/gateway failures only."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import random

import httpx
from anthropic import APIConnectionError

MAX_MODEL_RETRIES = 3

_MODEL_ERROR_CODES = {
    "overloaded_error", "rate_limit_error", "service_unavailable_error", "stream_error",
    "insufficient_quota", "authentication_error", "permission_denied",
}


class ModelStreamError(RuntimeError):
    def __init__(self, error: object) -> None:
        code = (error.get("code") or error.get("type")) if isinstance(error, dict) else None
        safe_code = code if isinstance(code, str) and code in _MODEL_ERROR_CODES else "model_stream_error"
        super().__init__(f"Model API streaming failed ({safe_code})")
        self.body = {"error": {"type": safe_code}}


class ModelHTTPError(RuntimeError):
    def __init__(self, response: httpx.Response) -> None:
        response.read()
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get("error") if isinstance(body, dict) else None
        normalized = ModelStreamError(error)
        super().__init__(f"Model API request failed (HTTP {response.status_code}, {normalized.body['error']['type']})")
        self.status_code = response.status_code
        self.response = response
        self.body = normalized.body


class ModelStreamInterrupted(RuntimeError):
    """The upstream stream closed without its completion marker."""


class ModelRetryExhausted(RuntimeError):
    def __init__(self) -> None:
        super().__init__("模型服务暂时不可用，自动重试 3 次后仍未恢复。已完成的命令不会重复执行，请稍后在原会话继续。")


def is_retryable_model_error(error: Exception) -> bool:
    status = getattr(error, "status_code", None)
    message = str(error).lower()
    # Permanent failures must not become retryable through a nested proxy message.
    if status in {401, 403, 404} or any(marker in message for marker in (
        "insufficient_quota", "quota exceeded", "credit balance", "insufficient balance",
        "invalid api key", "authentication_error", "permission_denied", "certificate_verify_failed",
    )):
        return False
    if status in {408, 409, 429, 500, 502, 503, 504, 529}:
        return True
    if isinstance(error, (ModelStreamInterrupted, APIConnectionError, httpx.TransportError, TimeoutError, ConnectionError)):
        return True
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        details = body.get("error", body)
        if isinstance(details, dict) and details.get("type") in {
            "overloaded_error", "rate_limit_error", "service_unavailable_error", "stream_error",
        }:
            return True
    # Gateways can wrap upstream overloads in 400/422 conversion errors.
    return status in {400, 422} and any(marker in message for marker in (
        "overloaded", "overloaded_error", "service_unavailable_error",
        "rate_limit_error", "concurrency limit", "too many concurrent",
    ))


def model_retry_delay(error: Exception, retry_number: int) -> float:
    delay = 2 ** retry_number + random.uniform(0, 0.5)
    headers = getattr(getattr(error, "response", None), "headers", {})
    retry_after = headers.get("retry-after")
    if retry_after:
        try:
            requested = float(retry_after)
        except (TypeError, ValueError):
            try:
                requested = (parsedate_to_datetime(str(retry_after)) - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                requested = 0
        if math.isfinite(requested):
            delay = max(delay, min(60, requested))
    return delay
