"""Article import, dry-run inspection, extraction, and preview routes."""

from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ... import levels
from ...fetch import FetchError, blocks_from_text, extract_article, extract_local_document, fetch_url
from ...services.imports import (
    ImportValidationError,
    build_import_preview,
    inspect_import_source,
    resolve_import_body,
)
from ..deps import get_app, require_weave_tutor, validate_language_pair
from ..errors import error_json_response
from ..schemas.imports import (
    ExtractFileBody,
    ImportBody,
    ImportExtractResponse,
    ImportInspectResponse,
    ImportJobResponse,
    ImportOptionsResponse,
    ImportPairBody,
    ImportPairResponse,
    ImportPreviewResponse,
    InspectBody,
    PreviewBody,
)

router = APIRouter(tags=["imports"])


@router.post("/api/import", response_model=ImportJobResponse)
def import_url(body: ImportBody) -> dict[str, Any]:
    """Queue a link, captured HTML, or pasted text to be woven into a lesson."""
    application = require_weave_tutor()
    try:
        source = resolve_import_body(
            url=body.url,
            html=body.html,
            text=body.text,
            source_url=body.source_url,
            title_hint=body.title_hint,
            byline_hint=body.byline_hint,
        )
    except ImportValidationError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        job = application.start_import(
            None,
            source.title_hint,
            body.level,
            body.ratio,
            body.weave,
            source=source,
            language_pair=body.language_pair,
        )
    except KeyError as exc:
        raise HTTPException(422, f"unknown language pair: {body.language_pair}") from exc
    return {"job_id": job.id, "status": job.status, "queued": application.jobs.active > 1}


@router.post("/api/import/inspect", response_model=ImportInspectResponse)
def import_inspect(body: InspectBody, request: Request = None) -> Any:  # type: ignore[assignment]
    """Dry-run article extraction without requiring a configured weave LLM."""
    application = get_app()
    try:
        source = resolve_import_body(
            url=body.url,
            html=body.html,
            text=body.text,
            source_url=body.source_url,
            title_hint=body.title_hint,
        )
    except ImportValidationError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        return inspect_import_source(
            source,
            library=application.library,
            pair=application.active_pair,
            proxy=application.settings.proxy,
            source_urls=(body.url, body.source_url),
            fetch_fn=fetch_url,
            extract_fn=extract_article,
            blocks_fn=blocks_from_text,
        )
    except FetchError as exc:
        return error_json_response(
            request,
            status_code=422,
            detail=str(exc),
            log_level="warning",
            log_message="Import inspect fetch failed (code=%s status=%s): %s",
            log_args=(exc.code, exc.status_code, exc),
            extra_body={
                "code": exc.code,
                "status_code": exc.status_code,
                "suggest_extension": exc.suggest_extension,
            },
        )


@router.post("/api/import/extract", response_model=ImportExtractResponse)
def import_extract(body: ExtractFileBody) -> dict[str, Any]:
    """Extract text and selectable chapters from a local .epub, .txt, or .md file."""
    filename = body.filename.strip()
    encoded = body.content_base64.strip()
    if "," in encoded and encoded.startswith("data:"):
        encoded = encoded.split(",", 1)[1]
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "content_base64 is not valid base64") from None
    try:
        return extract_local_document(filename, raw, pair=get_app().active_pair)
    except FetchError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/api/import/options", response_model=ImportOptionsResponse)
def import_options() -> dict[str, Any]:
    return levels.options(pair=get_app().active_pair)


@router.post("/api/import/pair", response_model=ImportPairResponse)
def switch_import_pair(body: ImportPairBody) -> dict[str, Any]:
    """Switch the active language pair (narrow route also allowed for Clipper)."""
    application = get_app()
    resolved_pair_id = validate_language_pair(body.active_pair)
    application.settings.update_saved({"active_pair": resolved_pair_id})
    application.reload_models()
    wants_preview = any(
        value is not None for value in (body.level, body.ratio, body.weave, body.subject)
    )
    preview = (
        build_import_preview(
            application.active_pair,
            level=body.level,
            ratio=body.ratio,
            weave=body.weave,
            subject=body.subject,
        )
        if wants_preview
        else None
    )
    return {
        "ok": True,
        "active_pair": application.active_pair.id,
        "language": application.active_pair.to_dict(),
        "weave_ready": bool(application.settings.resolve_llm("weave").ready),
        "options": levels.options(pair=application.active_pair),
        "preview": preview,
    }


@router.post("/api/import/preview", response_model=ImportPreviewResponse)
def import_preview(body: PreviewBody) -> dict[str, Any]:
    application = get_app()
    return build_import_preview(
        application.active_pair,
        level=body.level,
        ratio=body.ratio,
        weave=body.weave,
        subject=body.subject,
    )
