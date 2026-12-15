"""Tutor assist (explain/translate) and exercises/grading routes."""

from __future__ import annotations

import json
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ...diglot import content_fingerprint
from ...drills import build_offline_drills, build_offline_quiz
from ...grading import is_correct, is_provisional, may_fail
from ...languages import get_pair_or_default, resolve_language_name
from ...llm import LLMError
from ...tutor import Tutor, _trim_answer, cache_key
from ..deps import get_app, require_article, require_tutor
from ..schemas import AttemptBody, ExplainBody, TranslateBody

router = APIRouter()


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/api/explain")
def explain(body: ExplainBody) -> dict[str, Any]:
    """A longer, on-demand grammar explanation of a passage."""
    application = require_tutor()
    if not body.text.strip():
        raise HTTPException(400, "text is required")
    pair_id = application.active_pair.id
    application.store.log_scaffolding("explain", term=body.text.strip()[:60], language_pair=pair_id)
    key = cache_key(
        "explain", body.text.strip().lower(), (body.question or "").strip().lower(), pair=pair_id
    )
    data = application.cached(
        key,
        lambda: {
            "explanation": application.tutor.explain(
                text=body.text, sentence=body.sentence, question=body.question
            )
        },
    )
    return data or {"explanation": ""}


@router.post("/api/translate")
def translate(body: TranslateBody) -> dict[str, Any]:
    """Translate a passage the reader selected into any target language."""
    application = require_tutor()
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    if len(text) > 1200:
        text = text[:1200]
    pair = application.active_pair
    target = resolve_language_name(body.target, default_pair=pair)
    application.store.log_scaffolding("translate", term=text[:60], language_pair=pair.id)
    key = cache_key("translate", target, text.lower(), pair=pair.id)
    data = application.cached(
        key,
        lambda: {"translation": application.tutor.sentence_translation(sentence=text, target=target)},
    )
    return data or {"translation": ""}


@router.post("/api/explain/stream")
def explain_stream(body: ExplainBody) -> StreamingResponse:
    """Stream a grammar explanation token by token over SSE."""
    application = require_tutor()
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    pair_id = application.active_pair.id
    tutor = application.tutor
    application.store.log_scaffolding("explain", term=text[:60], language_pair=pair_id)
    key = cache_key("explain", text.lower(), (body.question or "").strip().lower(), pair=pair_id)
    cached = application.store.cache_get(key)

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
            final_text = _trim_answer("".join(parts).strip())
            payload = {"explanation": final_text}
            if final_text:
                application.store.cache_put(key, payload)
            yield _sse("done", {**payload, "cached": False})
        except LLMError as exc:
            yield _sse("error", {"detail": str(exc)})
        except Exception as exc:
            yield _sse("error", {"detail": f"Explanation stream failed: {exc}"})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/translate/stream")
def translate_stream(body: TranslateBody) -> StreamingResponse:
    """Stream a sentence translation token by token over SSE."""
    application = require_tutor()
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    if len(text) > 1200:
        text = text[:1200]
    pair = application.active_pair
    tutor = application.tutor
    target = resolve_language_name(body.target, default_pair=pair)
    application.store.log_scaffolding("translate", term=text[:60], language_pair=pair.id)
    key = cache_key("translate", target, text.lower(), pair=pair.id)
    cached = application.store.cache_get(key)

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
            yield _sse("error", {"detail": str(exc)})
        except Exception as exc:
            yield _sse("error", {"detail": f"Translation stream failed: {exc}"})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/article/{slug}/quiz")
def quiz(slug: str) -> dict[str, Any]:
    application = get_app()
    entry = require_article(application, slug)
    tutor = application.tutor
    if tutor is None:
        return {
            "slug": slug,
            "source": "offline",
            "questions": build_offline_quiz(entry.article),
            "note": (
                "Offline vocabulary check built from this lesson. "
                "Configure an AI model in Settings to unlock open-ended comprehension questions."
            ),
        }
    art_pair_id = getattr(entry.article, "language_pair", application.active_pair.id)
    if art_pair_id != application.active_pair.id:
        tutor = Tutor(tutor.client, pair=get_pair_or_default(art_pair_id))
    key = cache_key("quiz", content_fingerprint(entry.article), pair=art_pair_id)
    data = application.cached(key, lambda: {"questions": tutor.quiz(entry.article)})
    return {"slug": slug, "source": "tutor", "questions": (data or {}).get("questions", [])}


@router.get("/api/article/{slug}/drills")
def drills(slug: str) -> dict[str, Any]:
    application = get_app()
    entry = require_article(application, slug)
    tutor = application.tutor
    if tutor is None:
        return {
            "slug": slug,
            "source": "offline",
            "drills": build_offline_drills(entry.article),
        }
    art_pair_id = getattr(entry.article, "language_pair", application.active_pair.id)
    if art_pair_id != application.active_pair.id:
        tutor = Tutor(tutor.client, pair=get_pair_or_default(art_pair_id))
    key = cache_key("drills", content_fingerprint(entry.article), pair=art_pair_id)
    data = application.cached(key, lambda: {"drills": tutor.translation_drills(entry.article)})
    return {"slug": slug, "source": "tutor", "drills": (data or {}).get("drills", [])}


@router.post("/api/attempt")
def attempt(body: AttemptBody) -> dict[str, Any]:
    """Grade one exercise. Jev decides, the tutor explains."""
    application = get_app()
    answer = body.answer.strip()
    if not answer:
        raise HTTPException(400, "answer is required")

    if body.kind == "translate":
        if not (body.source and body.reference):
            raise HTTPException(400, "translate needs source and reference")
        verdict = application.grading.grade_translation(
            source=body.source, reference=body.reference, attempt=answer
        )
    elif body.kind == "cloze":
        verdict = application.grading.grade_cloze(
            sentence=body.question, blank=body.reference or "",
            target=body.reference or "", attempt=answer,
        )
    else:
        verdict = application.grading.grade_answer(
            question=body.question, reference=body.reference or "", attempt=answer
        )

    payload = verdict.to_dict()
    feedback: dict[str, Any] | None = None
    correct = is_correct(body.kind, payload)

    if application.tutor is not None and body.kind in ("translate", "comprehension"):
        feedback = application.tutor.translation_feedback(
            source=body.source or body.question,
            reference=body.reference or "",
            attempt=answer,
            verdict=payload,
        )

    if body.kind in ("translate", "cloze"):
        if correct:
            outcome = "correct"
        elif may_fail(payload):
            outcome = "incorrect"
        else:
            outcome = "unverified"
        application.store.save_attempt(
            slug=body.slug,
            question=body.question or body.source or "",
            answer=answer,
            verdict=outcome,
            score=payload.get("score"),
            feedback=(feedback or {}).get("summary"),
            language_pair=application.active_pair.id,
        )

    return {
        "verdict": payload,
        "feedback": feedback,
        "correct": correct,
        "provisional": is_provisional(payload),
        "may_fail": may_fail(payload),
    }


@router.get("/api/article/{slug}/attempts")
def attempts(slug: str) -> dict[str, Any]:
    application = get_app()
    return {"attempts": application.store.attempts_for(slug, language_pair=application.active_pair.id)}
