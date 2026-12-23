"""A minimal OpenAI-compatible chat client, used for the tutor features."""

from __future__ import annotations

import urllib as urllib
import urllib.error as _urllib_error  # noqa: F401
import urllib.request as _urllib_request  # noqa: F401

from .capabilities import (
    build_request_spec,
    classify_net_error,
    downgrade_on_http_error,
    is_fatal_http_status,
)
from .client import _STDLIB_URLOPEN, LLMClient
from .models import (
    _BACKOFF_SECONDS,
    _MAX_BUDGET,
    _MAX_HTTP_ERROR_BYTES,
    _MAX_HTTP_ERROR_CHARS,
    _RETRYABLE,
    MAX_LLM_RESPONSE_BYTES,
    LLMError,
    LLMResult,
    _CapabilityState,
    _RequestSpec,
)
from .protocol import (
    _content_text,
    _extract_delta_content,
    _iter_bounded_lines,
    _iter_sse_chunks,
    _loads_lenient,
    _open_response_body,
    _read_completion_response,
    _read_http_error_detail,
    _read_llm_bytes,
    _validate_completion_envelope,
)
from .thinking import _strip_thinking, _ThinkStreamFilter

__all__ = [
    "MAX_LLM_RESPONSE_BYTES",
    "_BACKOFF_SECONDS",
    "_MAX_BUDGET",
    "_MAX_HTTP_ERROR_BYTES",
    "_MAX_HTTP_ERROR_CHARS",
    "_RETRYABLE",
    "_STDLIB_URLOPEN",
    "LLMClient",
    "LLMError",
    "LLMResult",
    "_CapabilityState",
    "_RequestSpec",
    "_ThinkStreamFilter",
    "_content_text",
    "_extract_delta_content",
    "_iter_bounded_lines",
    "_iter_sse_chunks",
    "_loads_lenient",
    "_open_response_body",
    "_read_completion_response",
    "_read_http_error_detail",
    "_read_llm_bytes",
    "_strip_thinking",
    "_validate_completion_envelope",
    "build_request_spec",
    "classify_net_error",
    "downgrade_on_http_error",
    "is_fatal_http_status",
    "urllib",
]
