"""Stage 1 article ingestion: source resolution and structured extraction."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..fetch import FetchError, blocks_from_text, extract_article, fetch_url
from ..languages import LanguagePair
from .compat import _seam, call_compat
from .models import HtmlSource, ImportError_, ImportSource, TextSource, UrlSource


def _clean_str(value: str | None) -> str:
    return value.strip() if value else ""


def _apply_title_hint(
    source: ImportSource,
    title_hint: str | None,
    byline_hint: str | None = None,
) -> ImportSource:
    if isinstance(source, UrlSource):
        if not title_hint or source.title_hint:
            return source
        return UrlSource(url=source.url, title_hint=title_hint)
    if isinstance(source, HtmlSource):
        if not title_hint or source.title_hint:
            return source
        return HtmlSource(html=source.html, source_url=source.source_url, title_hint=title_hint)
    new_title = source.title_hint or title_hint
    new_byline = source.byline_hint or byline_hint
    if new_title == source.title_hint and new_byline == source.byline_hint:
        return source
    return TextSource(
        text=source.text,
        source_url=source.source_url,
        title_hint=new_title,
        byline_hint=new_byline,
    )


def _validate_strict_source_inputs(
    clean_url: str,
    clean_html: str,
    clean_text: str,
    *,
    error_cls: type[Exception],
) -> None:
    provided = int(bool(clean_url)) + int(bool(clean_html)) + int(bool(clean_text))
    if provided == 0:
        raise error_cls("give a link, captured html, or pasted article text")
    if provided > 1:
        raise error_cls("give only one of url, html, or text")


def resolve_import_source(
    *,
    source: ImportSource | None = None,
    url: str | None = None,
    html: str | None = None,
    text: str | None = None,
    source_url: str | None = None,
    title_hint: str | None = None,
    byline_hint: str | None = None,
    strict: bool = False,
    validate_source_url: Callable[[str | None], str | None] | None = None,
    error_cls: type[Exception] = ImportError_,
) -> ImportSource:
    """Resolve raw import inputs into a typed ``ImportSource``.

    When ``strict=True``, enforces mutual exclusivity across ``url``, ``html``,
    and ``text`` and runs ``validate_source_url`` (when supplied).
    """
    clean_hint = _clean_str(title_hint) or None
    clean_byline = _clean_str(byline_hint) or None
    if source is not None:
        return _apply_title_hint(source, clean_hint, clean_byline)

    clean_url = _clean_str(url)
    clean_html = _clean_str(html)
    clean_text = _clean_str(text)
    if strict:
        _validate_strict_source_inputs(clean_url, clean_html, clean_text, error_cls=error_cls)

    resolved_source_url = (
        validate_source_url(source_url)
        if validate_source_url is not None
        else (_clean_str(source_url) or None)
    )
    if clean_html:
        return HtmlSource(
            html=html or "",
            source_url=resolved_source_url or clean_url,
            title_hint=clean_hint,
        )
    if clean_text:
        return TextSource(
            text=text or "",
            source_url=resolved_source_url,
            title_hint=clean_hint,
            byline_hint=clean_byline,
        )
    if clean_url:
        return UrlSource(url=clean_url, title_hint=clean_hint)
    raise error_cls("no article to import: give a link or paste the text")


def _resolve_import_source(
    *,
    source: ImportSource | None,
    url: str | None,
    html: str | None,
    text: str | None,
    source_url: str | None,
    title_hint: str | None,
    byline_hint: str | None = None,
) -> ImportSource:
    return resolve_import_source(
        source=source,
        url=url,
        html=html,
        text=text,
        source_url=source_url,
        title_hint=title_hint,
        byline_hint=byline_hint,
    )


@dataclass
class ExtractedSource:
    extracted: dict[str, Any]
    final_url: str
    default_source_note: str | None
    hash_payload: str


_ExtractedPayload = ExtractedSource


def _extract_text_source(
    resolved_source: TextSource,
    *,
    resolved_pair: LanguagePair,
    min_words: int | None,
    effective_title_hint: str | None,
    progress: Any,
    blocks_fn: Any,
) -> ExtractedSource:
    final_url = _clean_str(resolved_source.source_url)
    if progress is not None:
        step_label = "Reading the article" if final_url else "Reading what you pasted"
        progress.step(step_label, done=1, total=1)
    kwargs: dict[str, Any] = {
        "pair": resolved_pair,
        "strip_headline": not bool(effective_title_hint),
        "title_hint": effective_title_hint,
    }
    if min_words is not None:
        kwargs["min_words"] = min_words
    extracted = call_compat(blocks_fn, resolved_source.text, **kwargs)
    clean_byline_hint = _clean_str(resolved_source.byline_hint)
    if clean_byline_hint and not _clean_str(extracted.get("byline")):
        extracted = {**extracted, "byline": clean_byline_hint}
    return ExtractedSource(
        extracted=extracted,
        final_url=final_url,
        default_source_note="pasted text",
        hash_payload=resolved_source.text,
    )


def _extract_html_source(
    resolved_source: HtmlSource,
    *,
    resolved_pair: LanguagePair,
    min_words: int | None,
    progress: Any,
    extract_fn: Any,
) -> ExtractedSource:
    if progress is not None:
        progress.check()
        progress.step("Reading the article", done=1, total=1)
    kwargs: dict[str, Any] = {"pair": resolved_pair}
    if min_words is not None:
        kwargs["min_words"] = min_words
    extracted = call_compat(extract_fn, resolved_source.html, **kwargs)
    return ExtractedSource(
        extracted=extracted,
        final_url=(resolved_source.source_url or extracted.get("canonical_url") or "").strip(),
        default_source_note="browser capture",
        hash_payload=resolved_source.html,
    )


def _extract_url_source(
    resolved_source: UrlSource,
    *,
    proxy: str | None,
    resolved_pair: LanguagePair,
    progress: Any,
    fetch_fn: Any,
    extract_fn: Any,
) -> ExtractedSource:
    if not resolved_source.url.strip():
        raise ImportError_("no article to import: give a link or paste the text")
    if progress is not None:
        progress.step("Fetching the page", done=0, total=1)
    html_text, fetched_url = fetch_fn(
        resolved_source.url, proxy=proxy, accept_language=resolved_pair.accept_language
    )
    if progress is not None:
        progress.check()
        progress.step("Reading the article", done=1)
    extracted = call_compat(extract_fn, html_text, pair=resolved_pair)
    return ExtractedSource(
        extracted=extracted,
        final_url=(fetched_url or extracted.get("canonical_url") or "").strip(),
        default_source_note=None,
        hash_payload="",
    )


def extract_import_source(
    resolved_source: ImportSource,
    *,
    pair: LanguagePair,
    proxy: str | None = None,
    min_words: int | None = None,
    title_hint: str | None = None,
    progress: Any = None,
    wrap_fetch_errors: bool = False,
    fetch_fn: Any = None,
    extract_fn: Any = None,
    blocks_fn: Any = None,
) -> ExtractedSource:
    """Extract structured blocks and metadata from a TextSource, HtmlSource, or UrlSource."""
    effective_title_hint = (title_hint if title_hint is not None else resolved_source.title_hint) or None
    try:
        if isinstance(resolved_source, TextSource):
            return _extract_text_source(
                resolved_source,
                resolved_pair=pair,
                min_words=min_words,
                effective_title_hint=effective_title_hint,
                progress=progress,
                blocks_fn=blocks_fn or _seam("blocks_from_text", blocks_from_text),
            )
        resolved_extract = extract_fn or _seam("extract_article", extract_article)
        if isinstance(resolved_source, HtmlSource):
            return _extract_html_source(
                resolved_source,
                resolved_pair=pair,
                min_words=min_words,
                progress=progress,
                extract_fn=resolved_extract,
            )
        return _extract_url_source(
            resolved_source,
            proxy=proxy,
            resolved_pair=pair,
            progress=progress,
            fetch_fn=fetch_fn or _seam("fetch_url", fetch_url),
            extract_fn=resolved_extract,
        )
    except FetchError as exc:
        if wrap_fetch_errors:
            raise ImportError_.from_fetch_error(exc) from None
        raise


def _extract_source(
    resolved_source: ImportSource,
    *,
    settings: Any,
    resolved_pair: LanguagePair,
    min_words: int,
    effective_title_hint: str | None,
    progress: Any,
) -> ExtractedSource:
    return extract_import_source(
        resolved_source,
        pair=resolved_pair,
        proxy=settings.proxy,
        min_words=min_words,
        title_hint=effective_title_hint,
        progress=progress,
        wrap_fetch_errors=True,
    )
