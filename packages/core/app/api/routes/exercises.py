"""Tutor assist routes: grammar explanations and sentence translations."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ...languages import LanguagePair, resolve_language_name
from ...llm import LLMError
from ...logging_setup import get_request_id, reset_request_id, set_request_id
from ...runtime import App
from ...tutor import Tutor, _trim_answer, cache_key
from ..deps import require_tutor
from ..schemas.exercises import ExplainBody, ExplainResponse, TranslateBody, TranslateResponse

log = logging.getLogger("diglot.exercises")
router = APIRouter()


def _require_tutor_context(
    *,
    slug: str | None = None,
    pair: str | None = None,
) -> tuple[App, Tutor, LanguagePair]:
    application = require_tutor()
    resolved_pair = application.pair_for_slug(slug, pair=pair)
    tutor = application.tutor_for_pair(resolved_pair)
    if tutor is None:
        raise HTTPException(
            503,
            "the tutor is not configured; set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL",
        )
    return application, tutor, resolved_pair


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _log_stream_exception(request_id: str, message: str, *args: Any) -> None:
    token = set_request_id(request_id)
    try:
        log.exception(message, *args)
    finally:
        reset_request_id(token)


def _cached_sse_stream(
    *,
    application: App,
    key: str,
    field_name: str,
    stream_fn: Callable[[], Iterable[str]],
    finalize: Callable[[str], str],
    extra_done: dict[str, Any] | None = None,
    log_label: str,
    log_context: str,
    generic_error_detail: str,
) -> StreamingResponse:
    cached = application.store.cache_get(key)
    request_id = get_request_id()
    done_extras = dict(extra_done or {})

    def generate() -> Iterator[str]:
        if isinstance(cached, dict) and cached.get(field_name):
            value = str(cached[field_name])
            yield _sse("delta", {"text": value})
            yield _sse("done", {field_name: value, **done_extras, "cached": True})
            return
        parts: list[str] = []
        try:
            for chunk in stream_fn():
                if chunk:
                    parts.append(chunk)
                    yield _sse("delta", {"text": chunk})
            final_text = finalize("".join(parts).strip())
            payload = {field_name: final_text}
            if final_text:
                application.store.cache_put(key, payload)
            yield _sse("done", {**payload, **done_extras, "cached": False})
        except LLMError as exc:
            _log_stream_exception(request_id, "%s LLM error %s", log_label, log_context)
            yield _sse("error", {"detail": str(exc), "request_id": request_id})
        except Exception:
            _log_stream_exception(request_id, "%s unexpected error %s", log_label, log_context)
            yield _sse("error", {"detail": generic_error_detail, "request_id": request_id})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/explain", response_model=ExplainResponse)
def explain(body: ExplainBody) -> dict[str, Any]:
    """An on-demand grammar explanation of a selected passage."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
    if not body.text.strip():
        raise HTTPException(400, "text is required")
    pair_id = pair.id
    key = cache_key(
        "explain", body.text.strip().lower(), (body.question or "").strip().lower(), pair=pair_id
    )
    data = application.cached(
        key,
        lambda: {
            "explanation": tutor.explain(
                text=body.text, sentence=body.sentence, question=body.question
            )
        },
    )
    return data or {"explanation": ""}


@router.post("/api/translate", response_model=TranslateResponse)
def translate(body: TranslateBody) -> dict[str, Any]:
    """Translate a selected passage into the requested language."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    if len(text) > 1200:
        text = text[:1200]
    target = resolve_language_name(body.target, default_pair=pair)
    key = cache_key("translate", target, text.lower(), pair=pair.id)
    data = application.cached(
        key,
        lambda: {"translation": tutor.sentence_translation(sentence=text, target=target)},
    )
    return data or {"translation": ""}


@router.post("/api/explain/stream")
def explain_stream(body: ExplainBody) -> StreamingResponse:
    """Stream a grammar explanation token by token over SSE."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    key = cache_key("explain", text.lower(), (body.question or "").strip().lower(), pair=pair.id)
    return _cached_sse_stream(
        application=application,
        key=key,
        field_name="explanation",
        stream_fn=lambda: tutor.stream_explain(
            text=text, sentence=body.sentence, question=body.question
        ),
        finalize=lambda raw: _trim_answer(raw, pair=pair),
        log_label="explain_stream",
        log_context=f"for pair={pair.id}",
        generic_error_detail="Explanation stream failed.",
    )


@router.post("/api/translate/stream")
def translate_stream(body: TranslateBody) -> StreamingResponse:
    """Stream a sentence translation token by token over SSE."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    if len(text) > 1200:
        text = text[:1200]
    target = resolve_language_name(body.target, default_pair=pair)
    key = cache_key("translate", target, text.lower(), pair=pair.id)
    return _cached_sse_stream(
        application=application,
        key=key,
        field_name="translation",
        stream_fn=lambda: tutor.stream_sentence_translation(sentence=text, target=target),
        finalize=lambda raw: raw,
        extra_done={"target": target},
        log_label="translate_stream",
        log_context=f"for pair={pair.id} target={target}",
        generic_error_detail="Translation stream failed.",
    )
