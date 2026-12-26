"""Import and lesson transfer/sharing routes."""

from __future__ import annotations

import base64
import binascii
import logging
import textwrap
import urllib.parse
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from ... import levels, transfer
from ...diglot import Article
from ...fetch import FetchError, blocks_from_text, extract_article, extract_local_document, fetch_url
from ...ingest import HtmlSource, ImportSource, TextSource, UrlSource
from ...ingest.pipeline import extract_import_source
from ...languages import get_registry, list_profiles
from ...levels import clamp_ratio, resolve_level, resolve_weave
from ...library import LibraryEntry
from ...runtime import App
from ..deps import get_app, require_article, require_weave_tutor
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
    ShareBody,
    TransferImportResponse,
    TransferInspectResponse,
)

log = logging.getLogger("diglot")
router = APIRouter(tags=["imports"])


def _validate_source_url(raw: str | None) -> str | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if any(ch in cleaned for ch in ("\r", "\n")):
        raise HTTPException(400, "invalid source_url")
    try:
        parsed = urllib.parse.urlparse(cleaned)
        port = parsed.port
    except ValueError:
        raise HTTPException(400, "invalid source_url") from None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise HTTPException(400, "source_url must use http:// or https://")
    if port is not None and not (1 <= port <= 65535):
        raise HTTPException(400, "invalid source_url")
    return cleaned


def _resolve_import_body(
    *,
    url: str | None,
    html: str | None,
    text: str | None,
    source_url: str | None,
    title_hint: str | None,
) -> ImportSource:
    clean_url = (url or "").strip()
    clean_html = (html or "").strip()
    clean_text = (text or "").strip()
    provided = sum(bool(v) for v in (clean_url, clean_html, clean_text))
    if provided == 0:
        raise HTTPException(400, "give a link, captured html, or pasted article text")
    if provided > 1:
        raise HTTPException(400, "give only one of url, html, or text")
    validated_source_url = _validate_source_url(source_url)
    clean_hint = (title_hint or "").strip() or None
    if clean_url:
        return UrlSource(url=clean_url, title_hint=clean_hint)
    if clean_html:
        return HtmlSource(
            html=html or "",
            source_url=validated_source_url or "",
            title_hint=clean_hint,
        )
    return TextSource(
        text=text or "",
        source_url=validated_source_url,
        title_hint=clean_hint,
    )


def _make_excerpt(paragraphs: list[str], limit: int = 280) -> str:
    prose = " ".join(" ".join(paragraphs).split())
    if len(prose) <= limit:
        return prose
    shortened = textwrap.shorten(prose, width=limit, placeholder="…")
    if shortened == "…":
        return prose[: limit - 1].rstrip() + "…"
    return shortened


def _normalize_match_url(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return ""
    try:
        parsed = urllib.parse.urlsplit(cleaned)
    except ValueError:
        return cleaned
    if not parsed.scheme or not parsed.netloc:
        return cleaned
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((scheme, netloc, path, parsed.query, ""))


def _find_url_duplicate(
    application: App,
    *,
    pair_id: str,
    source_urls: tuple[str | None, ...],
    canonical_url: str | None = None,
) -> dict[str, str] | None:
    source_candidates = {
        norm for raw in source_urls if (norm := _normalize_match_url(raw))
    }
    canonical_norm = _normalize_match_url(canonical_url)
    if not source_candidates and not canonical_norm:
        return None
    for entry in application.library.all(pair_id=pair_id):
        other = entry.article
        other_norm = _normalize_match_url(other.url)
        if not other_norm:
            continue
        if other_norm in source_candidates:
            return {"slug": other.slug, "title": other.title, "match": "same source"}
        if canonical_norm and other_norm == canonical_norm:
            return {"slug": other.slug, "title": other.title, "match": "same canonical url"}
    return None


@router.post("/api/import", response_model=ImportJobResponse)
def import_url(body: ImportBody) -> dict[str, Any]:
    """Queue a link, captured HTML, or pasted text to be woven into a lesson."""
    application = require_weave_tutor()
    source = _resolve_import_body(
        url=body.url,
        html=body.html,
        text=body.text,
        source_url=body.source_url,
        title_hint=body.title_hint,
    )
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
    source = _resolve_import_body(
        url=body.url,
        html=body.html,
        text=body.text,
        source_url=body.source_url,
        title_hint=body.title_hint,
    )
    pair = application.active_pair
    try:
        payload = extract_import_source(
            source,
            pair=pair,
            proxy=application.settings.proxy,
            title_hint=source.title_hint,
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

    extracted = payload.extracted
    final_url = payload.final_url or None
    blocks = extracted["blocks"]
    paragraphs = [b["text"] for b in blocks if b["kind"] == "p"]
    headings = [b["text"] for b in blocks if b["kind"] == "h"]
    plain_parts = [
        f"## {b['text']}" if b["kind"] == "h" else b["text"]
        for b in blocks
        if b["kind"] in ("h", "p")
    ]
    plain_text = "\n\n".join(plain_parts)
    excerpt = _make_excerpt(paragraphs, limit=280)
    title = (source.title_hint or extracted.get("title") or final_url or "Untitled").strip()

    canonical_url = extracted.get("canonical_url")
    duplicate = _find_url_duplicate(
        application,
        pair_id=pair.id,
        source_urls=(body.url, final_url, body.source_url),
        canonical_url=canonical_url,
    )

    return {
        "ok": True,
        "title": title,
        "byline": extracted.get("byline"),
        "lang": extracted.get("lang"),
        "canonical_url": canonical_url,
        "source_url": final_url,
        "words": extracted["words"],
        "paragraphs": len(paragraphs),
        "headings": len(headings),
        "excerpt": excerpt,
        "plain_text": plain_text,
        "warnings": extracted.get("warnings", []),
        "dropped_citations": extracted.get("dropped_citations", 0),
        "duplicate": duplicate,
    }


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


def _build_import_preview(
    application: App,
    *,
    level: str | None,
    ratio: float | None,
    weave: str | None,
    subject: str | None,
) -> dict[str, Any]:
    chosen = resolve_level(level)
    grain = resolve_weave(weave)
    amount = clamp_ratio(ratio, chosen)
    return {
        "level": chosen.code,
        "ratio": amount,
        "weave": grain.code,
        "weave_name": grain.name,
        "description": levels.describe(
            chosen,
            amount,
            grain,
            what=(subject or "article").strip(),
            pair=application.active_pair,
        ),
    }


@router.post("/api/import/pair", response_model=ImportPairResponse)
def switch_import_pair(body: ImportPairBody) -> dict[str, Any]:
    """Switch the active language pair (narrow route also allowed for Clipper)."""
    application = get_app()
    pair_id = body.active_pair.strip().lower()
    registry = get_registry()
    parts = pair_id.split("-")
    if len(parts) == 2 and parts[0] and parts[0] == parts[1]:
        raise HTTPException(
            400,
            f"invalid language pair {pair_id!r}: base and target language must differ",
        )
    if not registry.has(pair_id):
        profiles = ", ".join(p.code for p in list_profiles())
        raise HTTPException(
            422,
            f"unknown language pair {pair_id!r} (available languages: {profiles})",
        )
    resolved = registry.get(pair_id)
    application.settings.update_saved({"active_pair": resolved.id})
    application.reload_models()
    wants_preview = any(
        value is not None for value in (body.level, body.ratio, body.weave, body.subject)
    )
    preview = (
        _build_import_preview(
            application,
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
    return _build_import_preview(
        application,
        level=body.level,
        ratio=body.ratio,
        weave=body.weave,
        subject=body.subject,
    )


def _origin(application: App, entry: LibraryEntry) -> str:
    if not entry.imported:
        return "hand-made"
    weave = application.settings.resolve_llm("weave")
    model = weave.model if weave.ready else ""
    return f"woven by {model}" if model else "woven by a model"


def _free_slug(article: Article, application: App, *, requested: str | None) -> str:
    return application.library_files.allocate_slug(article, requested=requested)


@router.get(
    "/api/transfer/export/{slug}",
    response_class=Response,
    responses={
        200: {
            "description": "Exported diglot lesson Markdown.",
            "content": {"text/markdown": {"schema": {"type": "string"}}},
        }
    },
)
def export_passage(slug: str, creator: Annotated[str, Query(max_length=200)] = "") -> Response:
    application = get_app()
    entry = require_article(application, slug)
    text = transfer.export_text(entry, creator=creator.strip(), origin=_origin(application, entry))
    name = transfer.filename(entry.article)
    return Response(
        content=text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _verify_share(
    text: str, default_pair_id: str
) -> tuple[tuple[Article | None, transfer.Share, bool | None] | None, str]:
    if len(text.encode("utf-8")) > transfer.MAX_BYTES:
        return None, default_pair_id
    verified = transfer.verify(text)
    article = verified[0]
    if article is not None:
        return verified, getattr(article, "language_pair", None) or default_pair_id
    return verified, default_pair_id


@router.post("/api/transfer/inspect", response_model=TransferInspectResponse)
@router.post("/api/share/inspect", response_model=TransferInspectResponse)
def inspect_share(body: ShareBody) -> dict[str, Any]:
    application = get_app()
    verified, art_pair_id = _verify_share(body.text, application.active_pair.id)
    vocab_rev = application.store.vocab_revision(art_pair_id)

    def load_deck() -> list[dict[str, Any]]:
        return application.store.list_deck_terms(limit=5000, language_pair=art_pair_id)

    report = transfer.inspect(
        body.text,
        library=application.library,
        verified=verified,
        deck_rev=vocab_rev,
        deck_provider=load_deck,
    )
    if not report["ok"]:
        raise HTTPException(400, report.get("error") or "this does not look like a diglot lesson")
    return report


@router.post("/api/transfer/import", response_model=TransferImportResponse)
@router.post("/api/share/import", response_model=TransferImportResponse)
def import_share(body: ShareBody) -> dict[str, Any]:
    application = get_app()
    verified, art_pair_id = _verify_share(body.text, application.active_pair.id)
    vocab_rev = application.store.vocab_revision(art_pair_id)

    def load_deck() -> list[dict[str, Any]]:
        return application.store.list_deck_terms(limit=5000, language_pair=art_pair_id)

    report = transfer.inspect(
        body.text,
        library=application.library,
        verified=verified,
        deck_rev=vocab_rev,
        deck_provider=load_deck,
    )
    if not report["ok"]:
        raise HTTPException(400, report["error"])

    assert verified is not None
    article = verified[0]
    assert article is not None
    slug, _path = application.library_files.write_shared_passage(
        body.text, article, requested_slug=body.slug
    )
    log.info("imported shared lesson %s (%d words)", slug, report["stats"]["words"])
    return {"slug": slug, "title": article.title, "report": report}
