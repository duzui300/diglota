"""Import orchestration, taught-vocabulary tracking, and deck-aware weave signals."""

from __future__ import annotations

import re
import textwrap
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .. import levels
from ..config import Settings
from ..fetch import blocks_from_text, extract_article, fetch_url
from ..ingest import HtmlSource, ImportSource, TextSource, UrlSource, import_article
from ..ingest.pipeline import extract_import_source
from ..jobs import Job, JobManager
from ..languages import LanguagePair, get_pair
from ..levels import clamp_ratio, resolve_level, resolve_weave
from ..library import Library
from ..llm import LLMError
from ..store import Store
from ..tutor import Tutor


class ImportValidationError(ValueError):
    """Raised when user-supplied import parameters fail validation."""

DEFAULT_DECK_PAGE_LIMIT = 2000
_MAX_RETRY_TEXT_CHARS = 50_000
_MAX_RETRY_HTML_BYTES = 512 * 1024
_MATURE_SIGNAL_LIMIT = 30
_REVIEW_SIGNAL_LIMIT = 15


def _bounded_retry_html(html: str | None) -> str | None:
    if not html or not html.strip():
        return None
    if len(html.encode("utf-8")) <= _MAX_RETRY_HTML_BYTES:
        return html
    return None


def job_title(url: str, title_hint: str | None) -> str:
    """A readable label for the Activity panel."""
    if title_hint:
        return title_hint
    try:
        parsed = urllib.parse.urlparse(url if "://" in url else "https://" + url)
    except ValueError:
        return url
    site = parsed.netloc.removeprefix("www.")
    slug = urllib.parse.unquote(parsed.path.rstrip("/").rsplit("/", 1)[-1])
    name = re.sub(r"[_\-]+", " ", slug).strip()
    return f"{name.title()}, {site}" if name else site or url


def paste_title(text: str) -> str:
    """A label for a pasted import."""
    first = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    first = re.sub(r"^#{1,6}\s*", "", first).strip()
    if len(first) > 56:
        first = first[:55].rstrip() + "…"
    return f"{first}, pasted text" if first else "Pasted text"


def validate_source_url(raw: str | None) -> str | None:
    """Validate an optional HTTP(S) source URL, raising ``ImportValidationError`` on invalid input."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if any(ch in cleaned for ch in ("\r", "\n")):
        raise ImportValidationError("invalid source_url")
    try:
        parsed = urllib.parse.urlparse(cleaned)
        port = parsed.port
    except ValueError:
        raise ImportValidationError("invalid source_url") from None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ImportValidationError("source_url must use http:// or https://")
    if port is not None and not (1 <= port <= 65535):
        raise ImportValidationError("invalid source_url")
    return cleaned


def resolve_import_body(
    *,
    url: str | None,
    html: str | None,
    text: str | None,
    source_url: str | None,
    title_hint: str | None,
) -> ImportSource:
    """Validate mutually exclusive import payload fields and construct an ``ImportSource``."""
    clean_url = (url or "").strip()
    clean_html = (html or "").strip()
    clean_text = (text or "").strip()
    provided = sum(bool(v) for v in (clean_url, clean_html, clean_text))
    if provided == 0:
        raise ImportValidationError("give a link, captured html, or pasted article text")
    if provided > 1:
        raise ImportValidationError("give only one of url, html, or text")
    validated_source_url = validate_source_url(source_url)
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


def make_excerpt(paragraphs: list[str], limit: int = 280) -> str:
    """Build a compact plain-text excerpt from extracted paragraphs."""
    prose = " ".join(" ".join(paragraphs).split())
    if len(prose) <= limit:
        return prose
    shortened = textwrap.shorten(prose, width=limit, placeholder="…")
    if shortened == "…":
        return prose[: limit - 1].rstrip() + "…"
    return shortened


def normalize_match_url(raw: str | None) -> str:
    """Normalize a URL for duplicate comparison (case-insensitive scheme/host, no fragment/trailing slash)."""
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


def find_url_duplicate(
    library: Library,
    *,
    pair_id: str,
    source_urls: tuple[str | None, ...],
    canonical_url: str | None = None,
) -> dict[str, str] | None:
    """Check whether ``library`` already holds a lesson matching any source or canonical URL."""
    source_candidates = {
        norm for raw in source_urls if (norm := normalize_match_url(raw))
    }
    canonical_norm = normalize_match_url(canonical_url)
    if not source_candidates and not canonical_norm:
        return None
    for entry in library.all(pair_id=pair_id):
        other = entry.article
        other_norm = normalize_match_url(other.url)
        if not other_norm:
            continue
        if other_norm in source_candidates:
            return {"slug": other.slug, "title": other.title, "match": "same source"}
        if canonical_norm and other_norm == canonical_norm:
            return {"slug": other.slug, "title": other.title, "match": "same canonical url"}
    return None


def build_import_preview(
    pair: LanguagePair,
    *,
    level: str | None,
    ratio: float | None,
    weave: str | None,
    subject: str | None,
) -> dict[str, Any]:
    """Resolve level/ratio/weave settings and describe the resulting lesson preview."""
    chosen = resolve_level(level, pair=pair)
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
            pair=pair,
        ),
    }


def inspect_import_source(
    source: ImportSource,
    *,
    library: Library,
    pair: LanguagePair,
    proxy: str,
    source_urls: tuple[str | None, ...],
    fetch_fn: Any = fetch_url,
    extract_fn: Any = extract_article,
    blocks_fn: Any = blocks_from_text,
) -> dict[str, Any]:
    """Run dry-run extraction for ``source`` and assemble the inspection payload."""
    payload = extract_import_source(
        source,
        pair=pair,
        proxy=proxy,
        title_hint=source.title_hint,
        fetch_fn=fetch_fn,
        extract_fn=extract_fn,
        blocks_fn=blocks_fn,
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
    excerpt = make_excerpt(paragraphs, limit=280)
    title = (source.title_hint or extracted.get("title") or final_url or "Untitled").strip()

    canonical_url = extracted.get("canonical_url")
    duplicate = find_url_duplicate(
        library,
        pair_id=pair.id,
        source_urls=(*source_urls, final_url),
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


def _is_card_due(row: dict[str, Any], now: datetime) -> bool:
    reps = int(row.get("reps") or 0)
    lapses = int(row.get("lapses") or 0)
    due_at = row.get("due_at")
    if not due_at or (reps <= 0 and lapses <= 0):
        return False
    try:
        parsed = datetime.fromisoformat(str(due_at))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed <= now


def _collect_weave_candidates(
    rows: list[dict[str, Any]],
    now: datetime,
    *,
    mature_limit: int = _MATURE_SIGNAL_LIMIT,
) -> tuple[list[str], list[tuple[int, int, str]], set[str]]:
    mature: list[str] = []
    mature_seen: set[str] = set()
    review_candidates: list[tuple[int, int, str]] = []

    for row in rows:
        lemma = str(row.get("lemma") or row.get("term") or "").strip()
        if not lemma:
            continue
        key = lemma.lower()
        stage_name = str(row.get("stage") or "")
        lapses = int(row.get("lapses") or 0)

        if stage_name == "mature":
            if key not in mature_seen and len(mature) < mature_limit:
                mature_seen.add(key)
                mature.append(lemma)
            continue

        is_due = _is_card_due(row, now)
        if is_due or stage_name == "learning" or lapses >= 2:
            priority = (2 if lapses >= 2 else 0) + (1 if is_due else 0)
            review_candidates.append((lapses, priority, lemma))

    return mature, review_candidates, mature_seen


def _rank_review_lemmas(
    candidates: list[tuple[int, int, str]],
    exclude_keys: set[str],
    *,
    limit: int = _REVIEW_SIGNAL_LIMIT,
) -> list[str]:
    ranked = sorted(candidates, key=lambda item: (-item[0], -item[1], item[2].lower()))
    review: list[str] = []
    seen: set[str] = set(exclude_keys)
    for _lapses, _prio, lemma in ranked:
        key = lemma.lower()
        if key in seen:
            continue
        seen.add(key)
        review.append(lemma)
        if len(review) >= limit:
            break
    return review


def _source_job_metadata(
    source: ImportSource,
    title_hint: str | None,
    base_params: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    hint = title_hint or source.title_hint
    if isinstance(source, TextSource):
        label = hint or paste_title(source.text)
        retry = (
            {
                "text": source.text,
                "source_url": source.source_url,
                "title_hint": hint,
                **base_params,
            }
            if len(source.text) <= _MAX_RETRY_TEXT_CHARS
            else None
        )
        return label, retry

    if isinstance(source, HtmlSource):
        label = hint or job_title(source.source_url or "", None) or "Captured page"
        retry_html = _bounded_retry_html(source.html)
        if retry_html is not None:
            retry = {
                "html": retry_html,
                "source_url": source.source_url,
                "title_hint": hint,
                **base_params,
            }
        elif source.source_url:
            retry = {"source_url": source.source_url, "title_hint": hint, **base_params}
        else:
            retry = None
        return label, retry

    label = hint or job_title(source.url or "", None)
    retry = (
        {"url": source.url, "title_hint": hint, **base_params}
        if source.url
        else None
    )
    return label, retry


class ImportService:
    """Coordinate deck-aware weave signals and background lesson import jobs."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: Store,
        library: Library,
        jobs: JobManager,
        weave_cache: Any,
        get_active_pair: Callable[[], LanguagePair],
        get_weave_tutor: Callable[[], Tutor | None],
        deck_page_limit: int = DEFAULT_DECK_PAGE_LIMIT,
    ) -> None:
        self._settings = settings
        self._store = store
        self._library = library
        self._jobs = jobs
        self._weave_cache = weave_cache
        self._get_active_pair = get_active_pair
        self._get_weave_tutor = get_weave_tutor
        self._deck_page_limit = deck_page_limit

    def _load_deck_terms(self, target_pair: str) -> list[dict[str, Any]]:
        list_terms = getattr(self._store, "list_deck_terms", None)
        if callable(list_terms):
            terms: list[dict[str, Any]] = list_terms(limit=self._deck_page_limit, language_pair=target_pair)
            return terms
        return self._store.list_words(
            limit=self._deck_page_limit,
            include_preview=False,
            language_pair=target_pair,
        )

    def _load_deck_stages(self, target_pair: str) -> list[dict[str, Any]]:
        list_stages = getattr(self._store, "list_deck_stages", None)
        if callable(list_stages):
            stages: list[dict[str, Any]] = list_stages(limit=self._deck_page_limit, language_pair=target_pair)
            return stages
        return self._store.list_words(
            limit=self._deck_page_limit,
            include_preview=False,
            language_pair=target_pair,
        )

    def already_taught(
        self,
        *,
        exclude: str | None = None,
        pair_id: str | None = None,
        deck: list[dict[str, Any]] | None = None,
    ) -> dict[str, list[str]]:
        target_pair = pair_id or self._get_active_pair().id
        vocab_items: list[str] = []
        grammar_items: list[str] = []
        for entry in self._library.all(pair_id=target_pair):
            if exclude and entry.article.slug == exclude:
                continue
            vocab_items += [anchor.term for anchor in entry.article.vocab if anchor.term]
            grammar_items += [note.title for note in entry.article.grammar if note.title]
        rows = deck if deck is not None else self._load_deck_terms(target_pair)
        saved = [row.get("term") or "" for row in rows]
        return {"taught": vocab_items + [term for term in saved if term], "explained": grammar_items}

    def deck_weave_signals(
        self,
        *,
        pair_id: str | None = None,
        now: datetime | None = None,
        deck: list[dict[str, Any]] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Extract mature and due/struggling lemmas from the learner's deck for deck-aware weaving."""
        target_pair = pair_id or self._get_active_pair().id
        rows = deck if deck is not None else self._load_deck_stages(target_pair)
        ref_now = now or datetime.now(UTC)
        mature, candidates, mature_seen = _collect_weave_candidates(rows, ref_now)
        review = _rank_review_lemmas(candidates, mature_seen)
        return mature, review

    def start_import(
        self,
        url: str | None,
        title_hint: str | None,
        level: str | None = None,
        ratio: float | None = None,
        weave: str | None = None,
        text: str | None = None,
        source_url: str | None = None,
        html: str | None = None,
        source: ImportSource | None = None,
        language_pair: str | None = None,
    ) -> Job:
        if self._get_weave_tutor() is None:
            raise LLMError("the weave model is not configured")
        clean_pair = (language_pair or "").strip()
        pair = get_pair(clean_pair) if clean_pair else self._get_active_pair()
        chosen = resolve_level(level, pair=pair)
        grain = resolve_weave(weave)
        amount = clamp_ratio(ratio, chosen)

        def work(progress: Any) -> Any:
            tutor = self._get_weave_tutor()
            if tutor is None:
                raise LLMError("the weave model is not configured")
            deck_snapshot = self._load_deck_stages(pair.id)
            known = self.already_taught(pair_id=pair.id, deck=deck_snapshot)
            mature_words, review_words = self.deck_weave_signals(
                pair_id=pair.id, deck=deck_snapshot
            )
            result = import_article(
                url=url,
                settings=self._settings,
                tutor=tutor,
                title_hint=title_hint,
                progress=progress,
                level_code=chosen.code,
                ratio=amount,
                weave=grain,
                cache=self._weave_cache,
                text=text,
                html=html,
                source=source,
                source_url=source_url,
                already_taught=known["taught"],
                already_explained=known["explained"],
                mature_words=mature_words,
                review_words=review_words,
                pair=pair,
            )
            self._library.refresh()
            return result

        base_params = {
            "level": chosen.code,
            "ratio": amount,
            "weave": grain.code,
            "language_pair": pair.id,
        }
        effective_source: ImportSource
        if source is not None:
            effective_source = source
        elif (html or "").strip():
            effective_source = HtmlSource(
                html=html or "",
                source_url=source_url or url or "",
                title_hint=title_hint,
            )
        elif (text or "").strip():
            effective_source = TextSource(
                text=text or "",
                source_url=source_url,
                title_hint=title_hint,
            )
        else:
            effective_source = UrlSource(
                url=url or "",
                title_hint=title_hint,
            )
        label, retry_params = _source_job_metadata(effective_source, title_hint, base_params)

        settings_note = f"{chosen.code}, {round(amount * 100)}% {pair.target.name}"
        return self._jobs.submit(
            kind="import",
            title=f"{label}. {settings_note}",
            work=work,
            language_pair=pair.id,
            retry_params=retry_params,
        )
