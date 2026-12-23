"""Data models, constants, and thread-safe capability state for ``app.llm``."""

from __future__ import annotations

import json
import threading
import urllib.request
from dataclasses import dataclass
from typing import Any

MAX_LLM_RESPONSE_BYTES = 4 * 1024 * 1024
_MAX_HTTP_ERROR_BYTES = 4096
_MAX_HTTP_ERROR_CHARS = 300

# Ceiling for automatic budget escalation. Reasoning models can spend 8k-16k
# hidden thinking tokens on a long weave; providers with lower 8k caps still
# auto-step down cleanly via the HTTP 400 fallback handler.
_MAX_BUDGET = 24_000

_RETRYABLE = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 522, 524, 529})

# Seconds to wait before each retry. Roughly exponential, and long enough to
# outlast a transient DNS or connection failure rather than walking straight
# into it again.
_BACKOFF_SECONDS = (1.0, 5.0, 12.0, 20.0)


class LLMError(RuntimeError):
    """The model could not be reached, or returned something unusable."""

    def __init__(self, message: str, *, status_code: int | None = None, fatal: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.fatal = fatal


@dataclass
class _RequestSpec:
    payload: dict[str, Any]
    headers: dict[str, str]
    budget: int
    timeout: int

    def build_http_request(self, base_url: str) -> urllib.request.Request:
        body = json.dumps({**self.payload, "max_tokens": self.budget}).encode()
        return urllib.request.Request(
            f"{base_url}/chat/completions",
            data=body,
            headers=self.headers,
            method="POST",
        )


@dataclass
class LLMResult:
    text: str
    model: str = ""
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    attempts: int = 1
    finish_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cached_tokens": self.cached_tokens,
            "attempts": self.attempts,
        }


@dataclass(frozen=True)
class _CapabilitySnapshot:
    supports_effort: bool
    supports_json_mode: bool
    supports_stream_options: bool
    is_reasoning_model: bool
    max_tokens_cap: int | None


class _CapabilityState:
    """Thread-safe record of learned per-endpoint model capabilities."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._supports_effort = True
        self._supports_json_mode = True
        self._supports_stream_options = True
        self._is_reasoning_model = False
        self._max_tokens_cap: int | None = None

    def snapshot(self) -> _CapabilitySnapshot:
        with self._lock:
            return _CapabilitySnapshot(
                supports_effort=self._supports_effort,
                supports_json_mode=self._supports_json_mode,
                supports_stream_options=self._supports_stream_options,
                is_reasoning_model=self._is_reasoning_model,
                max_tokens_cap=self._max_tokens_cap,
            )

    def max_cap(self) -> int:
        with self._lock:
            return self._max_tokens_cap or _MAX_BUDGET

    def disable_effort(self) -> None:
        with self._lock:
            self._supports_effort = False

    def disable_json_mode(self) -> None:
        with self._lock:
            self._supports_json_mode = False

    def disable_stream_options(self) -> None:
        with self._lock:
            self._supports_stream_options = False

    def set_max_tokens_cap(self, cap: int) -> None:
        with self._lock:
            self._max_tokens_cap = cap

    def mark_reasoning_model(self) -> None:
        with self._lock:
            self._is_reasoning_model = True
