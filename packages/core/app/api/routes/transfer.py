"""Lesson export and sharing transfer routes."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from ... import transfer
from ...diglot import Article
from ...library import LibraryEntry
from ...runtime import App
from ..deps import get_app, require_article
from ..schemas.imports import (
    ShareBody,
    TransferImportResponse,
    TransferInspectResponse,
)

log = logging.getLogger("diglot")
router = APIRouter(tags=["imports"])

_INVALID_SHARE_DETAIL = "this does not look like a diglot lesson"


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


def _inspect_shared_text(
    application: App,
    text: str,
) -> tuple[dict[str, Any], tuple[Article | None, transfer.Share, bool | None] | None]:
    verified, art_pair_id = _verify_share(text, application.active_pair.id)
    vocab_rev = application.store.vocab_revision(art_pair_id)

    def load_deck() -> list[dict[str, Any]]:
        return application.store.list_deck_terms(limit=5000, language_pair=art_pair_id)

    report = transfer.inspect(
        text,
        library=application.library,
        verified=verified,
        deck_rev=vocab_rev,
        deck_provider=load_deck,
    )
    if not report["ok"]:
        raise HTTPException(400, report.get("error") or _INVALID_SHARE_DETAIL)
    return report, verified


@router.post("/api/transfer/inspect", response_model=TransferInspectResponse)
@router.post("/api/share/inspect", response_model=TransferInspectResponse)
def inspect_share(body: ShareBody) -> dict[str, Any]:
    application = get_app()
    report, _verified = _inspect_shared_text(application, body.text)
    return report


@router.post("/api/transfer/import", response_model=TransferImportResponse)
@router.post("/api/share/import", response_model=TransferImportResponse)
def import_share(body: ShareBody) -> dict[str, Any]:
    application = get_app()
    report, verified = _inspect_shared_text(application, body.text)

    assert verified is not None
    article = verified[0]
    assert article is not None
    slug, _path = application.library_files.write_shared_passage(
        body.text, article, requested_slug=body.slug
    )
    log.info("imported shared lesson %s (%d words)", slug, report["stats"]["words"])
    return {"slug": slug, "title": article.title, "report": report}
