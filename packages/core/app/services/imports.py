"""Import orchestration, taught-vocabulary tracking, and deck-aware weave signals."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ..config import Settings
from ..ingest import HtmlSource, ImportSource, TextSource, import_article
from ..jobs import Job, JobManager
from ..languages import LanguagePair, get_pair
from ..levels import clamp_ratio, resolve_level, resolve_weave
from ..library import Library
from ..llm import LLMError
from ..store import Store
from ..tutor import Tutor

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


def _legacy_job_metadata(
    *,
    url: str | None,
    title_hint: str | None,
    text: str | None,
    source_url: str | None,
    html: str | None,
    base_params: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    if (html or "").strip():
        label = title_hint or job_title(source_url or url or "", None) or "Captured page"
        target_url = source_url or url
        retry_html = _bounded_retry_html(html)
        if retry_html is not None:
            retry: dict[str, Any] | None = {
                "html": retry_html,
                "source_url": target_url,
                "title_hint": title_hint,
                **base_params,
            }
        elif target_url:
            retry = {"source_url": target_url, "title_hint": title_hint, **base_params}
        else:
            retry = None
        return label, retry

    if (text or "").strip():
        label = title_hint or paste_title(text or "")
        retry = (
            {
                "text": text,
                "source_url": source_url,
                "title_hint": title_hint,
                **base_params,
            }
            if len(text or "") <= _MAX_RETRY_TEXT_CHARS
            else None
        )
        return label, retry

    label = title_hint or job_title(url or "", None)
    retry = (
        {"url": url, "title_hint": title_hint, **base_params}
        if url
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

    def already_taught(
        self,
        *,
        exclude: str | None = None,
        pair_id: str | None = None,
    ) -> dict[str, list[str]]:
        target_pair = pair_id or self._get_active_pair().id
        vocab_items: list[str] = []
        grammar_items: list[str] = []
        for entry in self._library.all(pair_id=target_pair):
            if exclude and entry.article.slug == exclude:
                continue
            vocab_items += [anchor.term for anchor in entry.article.vocab if anchor.term]
            grammar_items += [note.title for note in entry.article.grammar if note.title]
        saved = [
            row.get("term") or ""
            for row in self._store.list_words(
                limit=self._deck_page_limit,
                include_preview=False,
                language_pair=target_pair,
            )
        ]
        return {"taught": vocab_items + [term for term in saved if term], "explained": grammar_items}

    def deck_weave_signals(
        self,
        *,
        pair_id: str | None = None,
        now: datetime | None = None,
    ) -> tuple[list[str], list[str]]:
        """Extract mature and due/struggling lemmas from the learner's deck for deck-aware weaving."""
        target_pair = pair_id or self._get_active_pair().id
        rows = self._store.list_words(
            limit=self._deck_page_limit,
            include_preview=False,
            language_pair=target_pair,
        )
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
        chosen = resolve_level(level)
        grain = resolve_weave(weave)
        amount = clamp_ratio(ratio, chosen)
        clean_pair = (language_pair or "").strip()
        pair = get_pair(clean_pair) if clean_pair else self._get_active_pair()

        def work(progress: Any) -> Any:
            tutor = self._get_weave_tutor()
            if tutor is None:
                raise LLMError("the weave model is not configured")
            known = self.already_taught(pair_id=pair.id)
            mature_words, review_words = self.deck_weave_signals(pair_id=pair.id)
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
        if source is not None:
            label, retry_params = _source_job_metadata(source, title_hint, base_params)
        else:
            label, retry_params = _legacy_job_metadata(
                url=url,
                title_hint=title_hint,
                text=text,
                source_url=source_url,
                html=html,
                base_params=base_params,
            )

        settings_note = f"{chosen.code}, {round(amount * 100)}% {pair.target.name}"
        return self._jobs.submit(
            kind="import",
            title=f"{label}. {settings_note}",
            work=work,
            language_pair=pair.id,
            retry_params=retry_params,
        )
