"""Request spec construction, HTTP 400/422 capability downgrade, and error classification."""

from __future__ import annotations

import logging
import re
import urllib.error
from typing import Any

from .. import net
from .models import _MAX_BUDGET, LLMError, _CapabilityState, _RequestSpec

log = logging.getLogger("diglot.llm")

_FATAL_HTTP_STATUSES = frozenset({400, 401, 403, 404, 422})
_FATAL_NET_ERROR_CODES = frozenset({
    "https_downgrade",
    "redirect_method_change",
    "ssrf_blocked",
    "invalid_url",
    "tls_error",
})
_MAX_TOKENS_CAP_RE = re.compile(r"(?:max_tokens|maximum|limit|<=|at most)[^0-9]{0,24}(\d{3,6})", re.I)


def is_fatal_http_status(status_code: int | None) -> bool:
    return status_code in _FATAL_HTTP_STATUSES


def classify_net_error(exc: net.NetError) -> LLMError:
    fatal = exc.code in _FATAL_NET_ERROR_CODES
    return LLMError(str(exc), status_code=exc.status_code, fatal=fatal)


def _compute_initial_budget(
    max_tokens: int,
    *,
    timeout: int | None,
    scale_reasoning_budget: bool,
    is_reasoning_model: bool,
    max_tokens_cap: int | None,
) -> int:
    max_cap = max_tokens_cap or _MAX_BUDGET
    initial_budget = max_tokens
    if scale_reasoning_budget and is_reasoning_model:
        floor = 2400 if (timeout is not None and timeout <= 60) else 12000
        initial_budget = min(max_cap, max(max_tokens * 2, floor))
    return min(initial_budget, max_cap)


def build_request_spec(
    *,
    model: str,
    api_key: str,
    is_local: bool,
    default_effort: str,
    default_timeout: int,
    caps: _CapabilityState,
    system: str | None,
    user: str,
    max_tokens: int,
    temperature: float,
    effort: str | None,
    timeout: int | None,
    stream: bool,
    json_mode: bool = False,
    include_usage: bool = False,
    scale_reasoning_budget: bool = False,
) -> _RequestSpec:
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": user})

    snap = caps.snapshot()
    budget = _compute_initial_budget(
        max_tokens,
        timeout=timeout,
        scale_reasoning_budget=scale_reasoning_budget,
        is_reasoning_model=snap.is_reasoning_model,
        max_tokens_cap=snap.max_tokens_cap,
    )

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": budget,
        "temperature": temperature,
    }
    if json_mode and snap.supports_json_mode:
        payload["response_format"] = {"type": "json_object"}
    chosen_effort = effort if effort is not None else ("" if is_local else default_effort)
    # "none" is meaningful for templates that think by default (for example
    # Qwen in LM Studio): only the explicit field turns reasoning off.
    if chosen_effort and snap.supports_effort:
        payload["reasoning_effort"] = chosen_effort
    if stream:
        payload["stream"] = True
        if include_usage and snap.supports_stream_options:
            payload["stream_options"] = {"include_usage": True}

    headers = {
        "Content-Type": "application/json",
        "User-Agent": net.BROWSER_USER_AGENT,
        "Accept": "text/event-stream, application/json" if stream else "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    return _RequestSpec(
        payload=payload,
        headers=headers,
        budget=budget,
        timeout=timeout or default_timeout,
    )


def _downgrade_effort(
    code: int, low: str, _detail: str, spec: _RequestSpec, caps: _CapabilityState, model: str
) -> bool:
    if "reasoning_effort" not in spec.payload:
        return False
    if not any(tok in low for tok in ("reasoning", "effort", "unknown", "unrecognized")):
        return False
    spec.payload.pop("reasoning_effort", None)
    caps.disable_effort()
    log.warning("LLM %s rejected reasoning_effort (HTTP %d); retrying without it", model, code)
    return True


def _downgrade_json_mode(
    code: int, low: str, _detail: str, spec: _RequestSpec, caps: _CapabilityState, model: str
) -> bool:
    if "response_format" not in spec.payload:
        return False
    if "response_format" not in low and "json_object" not in low:
        return False
    spec.payload.pop("response_format", None)
    caps.disable_json_mode()
    log.warning("LLM %s rejected response_format (HTTP %d); retrying without it", model, code)
    return True


def _downgrade_max_tokens(
    code: int, low: str, detail: str, spec: _RequestSpec, caps: _CapabilityState, model: str
) -> bool:
    if "max_tokens" not in low or spec.budget <= 2048:
        return False
    match = _MAX_TOKENS_CAP_RE.search(detail)
    parsed_cap = int(match.group(1)) if match else 0
    new_cap = parsed_cap if 1024 <= parsed_cap < spec.budget else (8192 if spec.budget > 8192 else 4096)
    caps.set_max_tokens_cap(new_cap)
    spec.budget = min(spec.budget, new_cap)
    spec.payload["max_tokens"] = spec.budget
    log.warning("LLM %s rejected max_tokens (HTTP %d); capping to %d", model, code, spec.budget)
    return True


def _downgrade_stream_options(
    code: int, low: str, _detail: str, spec: _RequestSpec, caps: _CapabilityState, model: str
) -> bool:
    if "stream_options" not in spec.payload:
        return False
    if "stream_options" not in low and "include_usage" not in low:
        return False
    spec.payload.pop("stream_options", None)
    caps.disable_stream_options()
    log.warning("LLM %s rejected stream_options (HTTP %d); retrying without it", model, code)
    return True


def _downgrade_stream(
    code: int, low: str, _detail: str, spec: _RequestSpec, _caps: _CapabilityState, model: str
) -> bool:
    if not spec.payload.get("stream") or "stream" not in low:
        return False
    spec.payload.pop("stream", None)
    spec.payload.pop("stream_options", None)
    spec.headers["Accept"] = "application/json"
    log.warning("LLM %s rejected stream=true (HTTP %d); retrying non-streaming", model, code)
    return True


_DOWNGRADE_RULES = (
    _downgrade_effort,
    _downgrade_json_mode,
    _downgrade_max_tokens,
    _downgrade_stream_options,
    _downgrade_stream,
)


def downgrade_on_http_error(
    exc: urllib.error.HTTPError,
    detail: str,
    spec: _RequestSpec,
    caps: _CapabilityState,
    model: str,
) -> bool:
    """Auto-adapt on HTTP 400/422 caused by unsupported params or output caps."""
    if exc.code not in (400, 422):
        return False
    low = detail.lower()
    for rule in _DOWNGRADE_RULES:
        if rule(exc.code, low, detail, spec, caps, model):
            return True
    return False
