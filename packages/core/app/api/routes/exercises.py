"""Tutor assist routes: grammar explanations and sentence translations."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ...languages import LanguagePair, resolve_language_name
from ...runtime import App
from ...tutor import Tutor, cache_key, trim_answer
from ..deps import require_tutor
from ..schemas.exercises import ExplainBody, ExplainResponse, TranslateBody, TranslateResponse
from ..sse import cached_sse_stream

log = logging.getLogger("diglot.exercises")
router = APIRouter(tags=["exercises"])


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
    """Compatibility wrapper delegating cached SSE streaming to :mod:`app.api.sse`."""
    return cached_sse_stream(
        application=application,
        key=key,
        field_name=field_name,
        stream_fn=stream_fn,
        finalize=finalize,
        extra_done=extra_done,
        log_label=log_label,
        log_context=log_context,
        generic_error_detail=generic_error_detail,
        logger=log,
    )


@router.post("/api/explain", response_model=ExplainResponse)
def explain(body: ExplainBody) -> dict[str, Any]:
    """An on-demand grammar explanation of a selected passage."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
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
    if len(text) > 1200:
        text = text[:1200]
    target = resolve_language_name(body.target, default_pair=pair)
    key = cache_key("translate", target, text.lower(), pair=pair.id)
    data = application.cached(
        key,
        lambda: {"translation": tutor.sentence_translation(sentence=text, target=target)},
    )
    return data or {"translation": ""}


@router.post(
    "/api/explain/stream",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-Sent Events stream of grammar explanation deltas.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
def explain_stream(body: ExplainBody) -> StreamingResponse:
    """Stream a grammar explanation token by token over SSE."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
    text = body.text.strip()
    key = cache_key("explain", text.lower(), (body.question or "").strip().lower(), pair=pair.id)
    return _cached_sse_stream(
        application=application,
        key=key,
        field_name="explanation",
        stream_fn=lambda: tutor.stream_explain(
            text=text, sentence=body.sentence, question=body.question
        ),
        finalize=lambda raw: trim_answer(raw, pair=pair),
        log_label="explain_stream",
        log_context=f"for pair={pair.id}",
        generic_error_detail="Explanation stream failed.",
    )


@router.post(
    "/api/translate/stream",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-Sent Events stream of sentence translation deltas.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
def translate_stream(body: TranslateBody) -> StreamingResponse:
    """Stream a sentence translation token by token over SSE."""
    application, tutor, pair = _require_tutor_context(slug=body.slug, pair=body.pair)
    text = body.text.strip()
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
