"""OpenAI-compatible chat completions client with retry, downgrade, and SSE streaming."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from .. import net
from ..errors import OperationCancelled
from ..net.urls import is_local_base_url
from .capabilities import (
    build_request_spec,
    classify_net_error,
    downgrade_on_http_error,
    is_fatal_http_status,
)
from .models import (
    _BACKOFF_SECONDS,
    _MAX_BUDGET,
    _MAX_HTTP_ERROR_CHARS,
    _RETRYABLE,
    LLMError,
    LLMResult,
    _CapabilityState,
    _RequestSpec,
)
from .protocol import (
    _content_text,
    _extract_delta_content,
    _iter_sse_chunks,
    _loads_lenient,
    _open_response_body,
    _read_completion_response,
    _read_http_error_detail,
    _upstream_error_detail,
    _validate_completion_envelope,
)
from .thinking import _FENCE, _strip_thinking, _ThinkStreamFilter

log = logging.getLogger("diglot.llm")

_STDLIB_URLOPEN = urllib.request.urlopen


def _llm_package() -> Any:
    """Return the ``app.llm`` facade module so facade monkeypatches apply."""
    return sys.modules.get(__package__ or "")


class _TransportLLMError(LLMError):
    """Internal LLMError subclass for HTTP/NetError failures raised while opening a request."""


@dataclass(frozen=True)
class _ParsedCompletion:
    content: str
    model: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    cached_tokens: int
    has_reasoning: bool
    message_keys: list[str]


def _extract_usage_tokens(usage: dict[str, Any]) -> tuple[int, int, int, int]:
    details = usage.get("completion_tokens_details") or {}
    reasoning = int(details.get("reasoning_tokens") or 0)
    prompt_details = usage.get("prompt_tokens_details") or {}
    cached_raw = prompt_details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
    return (
        int(usage.get("prompt_tokens") or 0),
        int(usage.get("completion_tokens") or 0),
        reasoning,
        int(cached_raw),
    )


def _parse_completion_data(data: Any, *, default_model: str, caps: _CapabilityState) -> _ParsedCompletion:
    choice = _validate_completion_envelope(data, include_keys=True)
    raw_message = choice.get("message")
    message = raw_message if isinstance(raw_message, dict) else {}
    raw_content = _content_text(message)
    had_inline_think = "<think" in raw_content.lower()
    content = _strip_thinking(raw_content)
    has_reasoning = bool(message.get("reasoning_content")) or had_inline_think

    raw_usage = data.get("usage")
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    prompt_tokens, completion_tokens, reasoning, cached_tokens = _extract_usage_tokens(usage)
    if reasoning > 0 or has_reasoning:
        caps.mark_reasoning_model()
    return _ParsedCompletion(
        content=content,
        model=data.get("model") or default_model,
        finish_reason=choice.get("finish_reason") or "",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        reasoning_tokens=reasoning,
        cached_tokens=cached_tokens,
        has_reasoning=has_reasoning,
        message_keys=sorted(message),
    )


def _should_escalate_budget(
    parsed: _ParsedCompletion,
    *,
    spec: _RequestSpec,
    max_cap: int,
    budget_escalations: int,
    max_escalations: int,
) -> bool:
    return (
        not parsed.content
        and spec.budget < max_cap
        and budget_escalations < max_escalations
        and (parsed.finish_reason == "length" or parsed.reasoning_tokens > 0 or parsed.has_reasoning)
    )


def _iter_visible_sse_deltas(
    lines: Any,
    *,
    cancel_check: Callable[[], None] | None = None,
    api_key: str = "",
) -> Iterator[str]:
    think_filter = _ThinkStreamFilter()
    for chunk in _iter_sse_chunks(lines or (), cancel_check=cancel_check):
        if chunk.get("error"):
            detail = net.redact_secret(
                _upstream_error_detail(chunk["error"]),
                api_key,
                max_len=_MAX_HTTP_ERROR_CHARS,
            )
            raise LLMError(f"upstream error in stream: {detail}")
        choices = chunk.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            continue
        delta = choices[0].get("delta") or choices[0].get("message") or {}
        if not isinstance(delta, dict):
            continue
        piece = _extract_delta_content(delta)
        if not piece:
            continue
        visible = think_filter.feed(piece)
        if visible:
            yield visible
    tail = think_filter.flush()
    if tail:
        yield tail


def _build_llm_result(parsed: _ParsedCompletion, *, latency_ms: int, attempts_made: int) -> LLMResult:
    return LLMResult(
        text=parsed.content,
        model=parsed.model,
        latency_ms=latency_ms,
        prompt_tokens=parsed.prompt_tokens,
        completion_tokens=parsed.completion_tokens,
        reasoning_tokens=parsed.reasoning_tokens,
        cached_tokens=parsed.cached_tokens,
        attempts=attempts_made,
        finish_reason=parsed.finish_reason,
    )


def _is_non_retryable_transport(exc: _TransportLLMError) -> bool:
    return exc.fatal or (exc.status_code is not None and exc.status_code not in _RETRYABLE)


class LLMClient:
    """Chat completions against an OpenAI-compatible endpoint."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: int = 180,
        max_attempts: int = 3,
        effort: str = "low",
        proxy: str | None = None,
    ) -> None:
        if not (base_url and model) or (not api_key and not is_local_base_url(base_url)):
            raise LLMError(
                "LLM_BASE_URL, LLM_API_KEY and LLM_MODEL must all be set "
                "(in the Settings panel or .env; API key is optional for localhost)."
            )
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self.is_local = is_local_base_url(self.base_url)
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.proxy = (proxy or "").strip() or None
        # The tutor's jobs are extraction and short generation, not puzzle
        # solving; "low" keeps them fast. Raised per-call for the harder ones.
        self.effort = effort
        self._caps = _CapabilityState()

    def _redact(self, text: str, *, max_len: int = _MAX_HTTP_ERROR_CHARS) -> str:
        return net.redact_secret(text, self.api_key, max_len=max_len)

    def _open_request(self, request: urllib.request.Request, *, timeout: float) -> Any:
        # Preserve monkeypatched app.llm.urllib.request.urlopen and urllib.request.urlopen in tests.
        pkg = _llm_package()
        urllib_mod = getattr(pkg, "urllib", urllib) if pkg is not None else urllib
        urlopen = urllib_mod.request.urlopen
        if urlopen is not _STDLIB_URLOPEN:
            return urlopen(request, timeout=timeout)
        if urllib.request.urlopen is not _STDLIB_URLOPEN:
            return urllib.request.urlopen(request, timeout=timeout)
        policy = net.HttpPolicy(
            proxy=None if self.is_local else self.proxy,
            allow_private=self.is_local,
            pin_dns=not self.is_local and not self.proxy,
            max_redirects=5,
            allow_https_downgrade=self.is_local,
            strip_auth_on_cross_origin=True,
            reject_post_body_drop_redirect=True,
            use_ephemeral_cookies=False,
            per_attempt_timeout=float(timeout),
            total_deadline=float(timeout),
            max_attempts=1,
        )
        return net.open_http_stream(request, policy=policy, timeout=float(timeout))

    def _open_with_downgrade(
        self,
        spec: _RequestSpec,
        *,
        cancel_check: Callable[[], None] | None = None,
        max_adjustments: int = 3,
    ) -> tuple[Any, int]:
        """Open an HTTP stream, auto-downgrading unsupported params on HTTP 400/422.

        Returns ``(ctx_resp, extra_attempts)`` where ``extra_attempts`` counts
        downgrade retries performed before succeeding. Raises ``LLMError`` on
        classified HTTP or ``NetError`` failures, and lets ``OperationCancelled``
        or other transport exceptions propagate to the caller.
        """
        adjustments = 0
        while True:
            if cancel_check is not None:
                cancel_check()
            request = spec.build_http_request(self.base_url)
            try:
                return self._open_request(request, timeout=spec.timeout), adjustments
            except urllib.error.HTTPError as exc:
                detail = _read_http_error_detail(exc)
                if adjustments < max_adjustments and downgrade_on_http_error(
                    exc, detail, spec, self._caps, self.model
                ):
                    adjustments += 1
                    continue
                safe_detail = self._redact(detail, max_len=_MAX_HTTP_ERROR_CHARS)
                raise _TransportLLMError(
                    f"HTTP {exc.code}: {safe_detail}",
                    status_code=exc.code,
                    fatal=is_fatal_http_status(exc.code),
                ) from None
            except net.NetError as exc:
                classified = classify_net_error(exc)
                safe_msg = self._redact(str(classified))
                raise _TransportLLMError(
                    safe_msg,
                    status_code=classified.status_code,
                    fatal=classified.fatal,
                ) from None

    def _build_request_spec(
        self,
        *,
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
        return build_request_spec(
            model=self.model,
            api_key=self.api_key,
            is_local=self.is_local,
            default_effort=self.effort,
            default_timeout=self.timeout,
            caps=self._caps,
            system=system,
            user=user,
            max_tokens=max_tokens,
            temperature=temperature,
            effort=effort,
            timeout=timeout,
            stream=stream,
            json_mode=json_mode,
            include_usage=include_usage,
            scale_reasoning_budget=scale_reasoning_budget,
        )

    def _run_completion_attempt(
        self,
        spec: _RequestSpec,
        *,
        cancel_check: Callable[[], None] | None,
    ) -> tuple[_ParsedCompletion, int, int]:
        started = time.perf_counter()
        ctx_resp, extra_attempts = self._open_with_downgrade(spec, cancel_check=cancel_check)
        with ctx_resp as response:
            data = _read_completion_response(response, cancel_check=cancel_check)
        latency_ms = int((time.perf_counter() - started) * 1000)
        parsed = _parse_completion_data(data, default_model=self.model, caps=self._caps)
        return parsed, latency_ms, extra_attempts

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 1200,
        json_mode: bool = False,
        temperature: float = 0.2,
        effort: str | None = None,
        timeout: int | None = None,
        attempts: int | None = None,
        stream: bool = False,
        cancel_check: Callable[[], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> LLMResult:
        """Run one completion, with SSE streaming, 400 parameter fallback, and retries."""
        spec = self._build_request_spec(
            system=system,
            user=prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            effort=effort,
            timeout=timeout,
            stream=stream,
            json_mode=json_mode,
            include_usage=stream,
            scale_reasoning_budget=True,
        )
        last_error: Exception | None = None
        last_status: int | None = None
        last_fatal = False
        total_attempts = attempts or self.max_attempts
        attempts_made = 0
        budget_escalations = 0
        max_escalations = 1 if (timeout is not None and timeout <= 60) else 2

        attempt = 0
        while attempt < total_attempts:
            attempt += 1
            attempts_made += 1
            try:
                parsed, latency_ms, extra_attempts = self._run_completion_attempt(
                    spec, cancel_check=cancel_check
                )
                attempts_made += extra_attempts
                max_cap = self._caps.max_cap()
                if _should_escalate_budget(
                    parsed,
                    spec=spec,
                    max_cap=max_cap,
                    budget_escalations=budget_escalations,
                    max_escalations=max_escalations,
                ):
                    spec.budget = min(max(spec.budget * 3, 2000), max_cap)
                    budget_escalations += 1
                    attempt -= 1  # budget escalation does not consume a network retry
                    log.warning(
                        "LLM %s returned empty content after reasoning (finish=%r, reasoning=%d); escalating max_tokens to %d",
                        self.model, parsed.finish_reason, parsed.reasoning_tokens, spec.budget,
                    )
                    last_error = LLMError(
                        f"empty content after {parsed.reasoning_tokens} reasoning tokens; retrying at budget {spec.budget}"
                    )
                    continue

                if not parsed.content:
                    last_error = LLMError(
                        f"model returned no content (finish_reason={parsed.finish_reason!r}, "
                        f"reasoning_tokens={parsed.reasoning_tokens}, keys={parsed.message_keys})"
                    )
                    log.warning("LLM %s attempt %d/%d: %s", self.model, attempt, total_attempts, last_error)
                    if attempt >= total_attempts:
                        raise last_error
                    net.wait_retry(0.8 * attempt, cancel_check=cancel_check, cancel_event=cancel_event)
                    continue

                return _build_llm_result(parsed, latency_ms=latency_ms, attempts_made=attempts_made)
            except _TransportLLMError as exc:
                raw_msg = str(exc)
                safe_msg = self._redact(raw_msg, max_len=max(len(raw_msg), _MAX_HTTP_ERROR_CHARS))
                last_error = LLMError(safe_msg, status_code=exc.status_code, fatal=exc.fatal)
                last_status, last_fatal = exc.status_code, exc.fatal
                log.warning("LLM %s transport/HTTP error (status=%s): %s", self.model, exc.status_code, safe_msg)
                if _is_non_retryable_transport(exc):
                    break
            except OperationCancelled:
                raise
            except LLMError as exc:
                raw_msg = str(exc)
                safe_msg = self._redact(raw_msg, max_len=max(len(raw_msg), _MAX_HTTP_ERROR_CHARS))
                raise LLMError(safe_msg, status_code=exc.status_code, fatal=exc.fatal) from None
            except Exception as exc:  # network, timeout, malformed JSON
                safe_msg = self._redact(str(exc))
                last_error = LLMError(safe_msg)
                log.warning(
                    "LLM %s attempt %d/%d error: %s: %s",
                    self.model,
                    attempt,
                    total_attempts,
                    type(exc).__name__,
                    safe_msg,
                )

            if attempt < total_attempts:
                net.wait_retry(
                    _BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)],
                    cancel_check=cancel_check,
                    cancel_event=cancel_event,
                )

        last_text = str(last_error) if last_error is not None else "unknown error"
        safe_last = self._redact(last_text, max_len=max(len(last_text), _MAX_HTTP_ERROR_CHARS))
        raise LLMError(
            f"LLM call failed after {attempts_made} attempt(s): {safe_last}",
            status_code=last_status,
            fatal=last_fatal,
        ) from None

    def complete_json(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 1200,
        effort: str | None = None,
        timeout: int | None = None,
        attempts: int | None = None,
        cancel_check: Callable[[], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[Any, LLMResult]:
        """Complete and parse JSON, tolerating fences and surrounding prose."""
        cleaned = ""
        for budget in (max_tokens, min(max_tokens * 3, _MAX_BUDGET)):
            if cancel_check is not None:
                cancel_check()
            result = self.complete(
                prompt,
                system=system,
                max_tokens=budget,
                json_mode=True,
                effort=effort,
                timeout=timeout,
                attempts=attempts,
                cancel_check=cancel_check,
                cancel_event=cancel_event,
            )
            cleaned = _FENCE.sub("", result.text).strip()
            parsed = _loads_lenient(cleaned)
            if parsed is not None:
                return parsed, result
            if result.finish_reason != "length":
                break
        safe_preview = self._redact(cleaned, max_len=300)
        raise LLMError(f"could not parse JSON from: {safe_preview!r}")

    def stream_chat(
        self,
        system: str | None,
        user: str,
        *,
        max_tokens: int = 800,
        temperature: float = 0.2,
        effort: str | None = None,
        timeout: int | None = None,
        cancel_check: Callable[[], None] | None = None,
    ) -> Iterator[str]:
        """Yield visible text deltas from an OpenAI-compatible SSE stream."""
        spec = self._build_request_spec(
            system=system,
            user=user,
            max_tokens=max_tokens,
            temperature=temperature,
            effort=effort,
            timeout=timeout,
            stream=True,
        )
        try:
            ctx_resp, _ = self._open_with_downgrade(spec, cancel_check=cancel_check)
        except OperationCancelled:
            raise
        except LLMError as exc:
            raw_msg = str(exc)
            safe_msg = self._redact(raw_msg, max_len=max(len(raw_msg), _MAX_HTTP_ERROR_CHARS))
            raise LLMError(safe_msg, status_code=exc.status_code, fatal=exc.fatal) from None
        except Exception as exc:
            safe_msg = self._redact(str(exc))
            raise LLMError(f"LLM stream failed: {safe_msg}") from None

        try:
            with ctx_resp as response:
                json_text, line_iter = _open_response_body(response, cancel_check=cancel_check)
                if json_text is not None:
                    try:
                        data = json.loads(json_text)
                    except json.JSONDecodeError as exc:
                        safe_msg = self._redact(str(exc))
                        raise LLMError(f"malformed completion payload: {safe_msg}") from None
                    choice = _validate_completion_envelope(data, include_keys=False)
                    msg = choice.get("message") or {}
                    cleaned = _strip_thinking(_content_text(msg) if isinstance(msg, dict) else "")
                    if cleaned:
                        yield cleaned
                    return
                yield from _iter_visible_sse_deltas(
                    line_iter,
                    cancel_check=cancel_check,
                    api_key=self.api_key,
                )
        except OperationCancelled:
            raise
        except LLMError as exc:
            raw_msg = str(exc)
            safe_msg = self._redact(raw_msg, max_len=max(len(raw_msg), _MAX_HTTP_ERROR_CHARS))
            raise LLMError(safe_msg, status_code=exc.status_code, fatal=exc.fatal) from None
        except Exception as exc:
            safe_msg = self._redact(str(exc))
            raise LLMError(f"LLM stream failed: {safe_msg}") from None
