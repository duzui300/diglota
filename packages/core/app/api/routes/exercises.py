"""Tutor assist routes: grammar explanations and sentence translations."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ...languages import LanguagePair, resolve_language_name
from ...llm import LLMError
from ...logging_setup import get_request_id, reset_request_id, set_request_id
from ...runtime import App
from ...tutor import Tutor, _trim_answer, cache_key
from ..deps import require_tutor
from ..schemas import ExplainBody, ExplainResponse, TranslateBody, TranslateResponse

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
    pair_id = pair.id
    key = cache_key("explain", text.lower(), (body.question or "").strip().lower(), pair=pair_id)
    cached = application.store.cache_get(key)
    request_id = get_request_id()

    def generate() -> Iterator[str]:
        if isinstance(cached, dict) and cached.get("explanation"):
            explanation = str(cached["explanation"])
            yield _sse("delta", {"text": explanation})
            yield _sse("done", {"explanation": explanation, "cached": True})
            return
        parts: list[str] = []
        try:
            for chunk in tutor.stream_explain(
                text=text, sentence=body.sentence, question=body.question
            ):
                if chunk:
                    parts.append(chunk)
                    yield _sse("delta", {"text": chunk})
            final_text = _trim_answer("".join(parts).strip(), pair=pair)
            payload = {"explanation": final_text}
            if final_text:
                application.store.cache_put(key, payload)
            yield _sse("done", {**payload, "cached": False})
        except LLMError as exc:
            token = set_request_id(request_id)
            try:
                log.exception("explain_stream LLM error for pair=%s", pair_id)
            finally:
                reset_request_id(token)
            yield _sse("error", {"detail": str(exc), "request_id": request_id})
        except Exception:
            token = set_request_id(request_id)
            try:
                log.exception("explain_stream unexpected error for pair=%s", pair_id)
            finally:
                reset_request_id(token)
            yield _sse("error", {"detail": "Explanation stream failed.", "request_id": request_id})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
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
    cached = application.store.cache_get(key)
    request_id = get_request_id()

    def generate() -> Iterator[str]:
        if isinstance(cached, dict) and cached.get("translation"):
            translation = str(cached["translation"])
            yield _sse("delta", {"text": translation})
            yield _sse("done", {"translation": translation, "target": target, "cached": True})
            return
        parts: list[str] = []
        try:
            for chunk in tutor.stream_sentence_translation(sentence=text, target=target):
                if chunk:
                    parts.append(chunk)
                    yield _sse("delta", {"text": chunk})
            final_text = "".join(parts).strip()
            payload = {"translation": final_text}
            if final_text:
                application.store.cache_put(key, payload)
            yield _sse("done", {**payload, "target": target, "cached": False})
        except LLMError as exc:
            token = set_request_id(request_id)
            try:
                log.exception("translate_stream LLM error for pair=%s target=%s", pair.id, target)
            finally:
                reset_request_id(token)
            yield _sse("error", {"detail": str(exc), "request_id": request_id})
        except Exception:
            token = set_request_id(request_id)
            try:
                log.exception("translate_stream unexpected error for pair=%s target=%s", pair.id, target)
            finally:
                reset_request_id(token)
            yield _sse("error", {"detail": "Translation stream failed.", "request_id": request_id})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
