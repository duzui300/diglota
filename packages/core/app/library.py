"""The article library: the corpus on disk, plus anything imported since.

Ordering in the library is by difficulty rather than by date, because the
useful question for a learner is "what can I read next that I can actually
handle", not "what did the author write most recently". A ``shelf`` is derived
from the share of words that are Spanish: a text that is 30% Spanish is a
gentler read than one that is 80%, whatever they are about.

Coverage -- how much of an article's focus vocabulary the learner has already
saved -- is computed per request from the vocabulary table. It is the single
most motivating number in the app: watching an unread article go from 12% known
to 40% known because of reading you have already done is visible proof of
progress that a streak counter cannot give.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import vocab
from .diglot import Article, parse_file
from .languages import DEFAULT_PAIR, LanguagePair, get_pair_or_default
from .library_coverage import CoverageCache, _normalise_deck, _normalise_term

log = logging.getLogger("diglot.library")

# Difficulty bands, by the share of target-language words.
SHELVES = DEFAULT_PAIR.shelves


def shelf_for(ratio: float, *, pair: LanguagePair | None = None) -> tuple[str, str]:
    return (pair or DEFAULT_PAIR).shelf_for(ratio)


def deck_signature(deck: Iterable[dict[str, Any]]) -> int:
    """A cheap fingerprint of what the deck actually contains."""
    return hash(
        tuple(
            sorted(
                (
                    str(word.get("term") or ""),
                    str(word.get("lemma") or ""),
                    str(word.get("gloss") or ""),
                )
                for word in deck
            )
        )
    )


@dataclass
class LibraryEntry:
    article: Article
    imported: bool
    path: Path | None = None

    def to_dict(self, *, with_blocks: bool = False) -> dict[str, Any]:
        data = self.article.to_dict(with_blocks=with_blocks)
        data["imported"] = self.imported
        pair = get_pair_or_default(getattr(self.article, "language_pair", None))
        ratio = data["stats"].get("target_ratio", data["stats"]["spanish_ratio"])
        shelf, description = shelf_for(ratio, pair=pair)
        data["shelf"] = shelf
        data["shelf_description"] = description
        data["focus_count"] = len(self.article.focus_pairs())
        return data


class Library:
    """Loads and holds every article, from both the corpus and the imports."""

    def __init__(
        self, corpus_dir: Path, library_dir: Path, *, pair_id: str = DEFAULT_PAIR.id
    ) -> None:
        self.corpus_dir = corpus_dir
        self.library_dir = library_dir
        self.pair_id = pair_id
        self._refresh_lock = threading.Lock()
        self._lock = threading.Lock()
        self._entries: dict[str, LibraryEntry] = {}
        # Incremental parse cache keyed by path -> ((mtime_ns, size, pair_id), articles).
        self._file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]] = {}
        self._loaded = False
        # Bumped whenever the shelves change, so derived indexes (the glossary)
        # can tell whether they are stale without diffing the whole library.
        self.revision = 0
        # Coverage is a stemming pass over every Spanish word in the article, and
        # the shelf asks for it for all of them on every visit. Cached against
        # the two things that can change it -- which articles exist, and what is
        # in the deck -- like the corpus graph, for the same reason.
        self._coverage_cache = CoverageCache(
            default_pair_id=pair_id,
            signature_fn=lambda deck: deck_signature(deck),
        )

    # -- loading ---------------------------------------------------------- #

    def refresh(self) -> None:
        with self._refresh_lock:
            with self._lock:
                prev_file_cache = dict(self._file_cache)
                prev_entries = dict(self._entries)
                prev_loaded = self._loaded
                pair_id = self.pair_id
                start_revision = self.revision

            entries: dict[str, LibraryEntry] = {}
            new_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]] = {}
            seen_paths: set[Path] = set()
            changed = not prev_loaded

            changed = _scan_directory(
                self.corpus_dir,
                imported=False,
                pair_id=pair_id,
                prev_file_cache=prev_file_cache,
                prev_entries=prev_entries,
                entries=entries,
                new_file_cache=new_file_cache,
                seen_paths=seen_paths,
            ) or changed
            changed = _scan_directory(
                self.library_dir,
                imported=True,
                pair_id=pair_id,
                prev_file_cache=prev_file_cache,
                prev_entries=prev_entries,
                entries=entries,
                new_file_cache=new_file_cache,
                seen_paths=seen_paths,
            ) or changed

            if any(p not in seen_paths for p in prev_file_cache):
                changed = True

            with self._lock:
                if set(entries) != set(self._entries) or self.revision != start_revision:
                    changed = True
                self._entries = entries
                self._file_cache = new_file_cache
                self._loaded = True
                if changed:
                    self._coverage_cache.clear()
                    self.revision += 1

    def _ensure(self) -> None:
        if not self._loaded:
            self.refresh()

    # -- access ----------------------------------------------------------- #

    def all(self, *, pair_id: str | None = None) -> list[LibraryEntry]:
        self._ensure()
        with self._lock:
            entries = list(self._entries.values())
        if pair_id:
            entries = [e for e in entries if e.article.language_pair == pair_id]
        return sorted(
            entries,
            key=lambda e: (e.article.stats().get("target_ratio", e.article.stats()["spanish_ratio"]), e.article.title),
        )

    def get(self, slug: str) -> LibraryEntry | None:
        self._ensure()
        with self._lock:
            return self._entries.get(slug)

    def slugs(self) -> list[str]:
        self._ensure()
        with self._lock:
            return list(self._entries)

    def starter_pair_ids(self) -> list[str]:
        """Sorted language-pair IDs that have at least one bundled starter corpus lesson."""
        self._ensure()
        with self._lock:
            return sorted(
                {
                    str(getattr(entry.article, "language_pair", "") or "").strip().lower()
                    for entry in self._entries.values()
                    if not entry.imported and getattr(entry.article, "language_pair", None)
                }
            )

    def __len__(self) -> int:
        self._ensure()
        with self._lock:
            return len(self._entries)

    def add_article(self, slug: str, article: Article, *, imported: bool = True,
                    path: Path | None = None) -> None:
        """Register an article that was just written to disk."""
        self._ensure()
        with self._refresh_lock:
            file_stat = None
            if path is not None:
                try:
                    file_stat = path.stat()
                except OSError:
                    file_stat = None
            with self._lock:
                self._entries[slug] = LibraryEntry(article, imported=imported, path=path)
                if path is not None and file_stat is not None:
                    self._file_cache[path] = (
                        (file_stat.st_mtime_ns, file_stat.st_size, self.pair_id),
                        [article],
                    )
                self._loaded = True
                self._coverage_cache.clear()
                self.revision += 1

    # -- derived views ---------------------------------------------------- #

    def coverage(
        self,
        article: Article,
        deck: list[dict[str, Any]] | None = None,
        *,
        sig: int | None = None,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        known_stems: set[str] | None = None,
        known_norm: set[str] | None = None,
        cache_key: str | None = None,
    ) -> dict[str, Any]:
        """How much of an article the learner already has."""
        with self._lock:
            rev = self.revision
        return self._coverage_cache.get_or_compute(
            article,
            revision=rev,
            measure=self._measure_coverage,
            deck=deck,
            sig=sig,
            deck_rev=deck_rev,
            deck_provider=deck_provider,
            known_stems=known_stems,
            known_norm=known_norm,
            default_pair_id=self.pair_id,
            cache_key=cache_key,
        )

    def _measure_coverage(
        self,
        article: Article,
        deck: list[dict[str, Any]],
        *,
        known_stems: set[str] | None = None,
        known_norm: set[str] | None = None,
    ) -> dict[str, Any]:
        pair = get_pair_or_default(getattr(article, "language_pair", None))
        pairs = article.focus_pairs()
        if known_norm is None:
            known_norm = _normalise_deck(deck)

        if pairs:
            hit = [p for p in pairs if _normalise_term(p.es) in known_norm
                   or _normalise_term(pair.target.head_word(p.es)) in known_norm]
        else:
            hit = []
        missing = [p.es for p in pairs if p not in hit]

        text = vocab.text_coverage(article, deck, pair=pair, known=known_stems)
        band, advice = vocab.verdict(text["token_ratio"], pair=pair)
        return {
            "total": len(pairs),
            "known": len(hit),
            "ratio": round(len(hit) / len(pairs), 3) if pairs else 1.0,
            "missing": missing[:12],
            "text": text,
            "band": band,
            "advice": advice,
        }

    def passages_per_file(self, entries: Iterable[LibraryEntry] | None = None) -> dict[str, int]:
        """How many passages each file holds, keyed by path."""
        self._ensure()
        counts: dict[str, int] = {}
        for entry in (self.all() if entries is None else entries):
            if entry.path is None:
                continue
            key = str(entry.path)
            counts[key] = counts.get(key, 0) + 1
        return counts

    def catalogue(
        self,
        deck: list[dict[str, Any]] | None,
        progress: dict[str, dict[str, Any]],
        *,
        pair_id: str | None = None,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        self._ensure()
        entries = self.all(pair_id=pair_id)
        with self._lock:
            rev = self.revision
        coverage_by_slug = self._coverage_cache.resolve_batch(
            (entry.article for entry in entries),
            revision=rev,
            measure=self._measure_coverage,
            deck=deck,
            deck_rev=deck_rev,
            deck_provider=deck_provider,
            pair_id=pair_id,
            default_pair_id=self.pair_id,
        )
        return [
            _project_catalogue_entry(
                entry,
                coverage_by_slug[entry.article.slug],
                progress.get(entry.article.slug),
            )
            for entry in entries
        ]

    def vocabulary_index(self, *, pair_id: str | None = None) -> dict[str, dict[str, Any]]:
        """Every focus phrase in the library (optionally filtered by ``pair_id``)."""
        index: dict[str, dict[str, Any]] = {}
        for entry in self.all(pair_id=pair_id):
            for pair in entry.article.focus_pairs():
                key = pair.es.strip().lower()
                record = index.setdefault(key, {"term": pair.es, "gloss": pair.en, "articles": []})
                if pair.en and not record["gloss"]:
                    record["gloss"] = pair.en
                record["articles"].append({"slug": entry.article.slug, "title": entry.article.title})
        return index


def _scan_directory(
    directory: Path,
    *,
    imported: bool,
    pair_id: str,
    prev_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]],
    prev_entries: dict[str, LibraryEntry],
    entries: dict[str, LibraryEntry],
    new_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]],
    seen_paths: set[Path],
) -> bool:
    """Scan one markdown directory incrementally, returning whether any entry changed."""
    changed = False
    for path in _markdown_files(directory):
        try:
            st = path.stat()
        except OSError:
            continue
        seen_paths.add(path)
        file_key = (st.st_mtime_ns, st.st_size, pair_id)
        cached = prev_file_cache.get(path)
        if cached is not None and cached[0] == file_key:
            articles = cached[1]
        else:
            articles = list(_safe_parse(path))
            changed = True
        new_file_cache[path] = (file_key, articles)
        for article in articles:
            if not imported and article.slug in entries:
                continue
            prev = prev_entries.get(article.slug)
            if (
                prev is not None
                and prev.article is article
                and prev.imported == imported
                and prev.path == path
            ):
                entries[article.slug] = prev
            else:
                entries[article.slug] = LibraryEntry(article, imported=imported, path=path)
                changed = True
    return changed


def _project_catalogue_entry(
    entry: LibraryEntry,
    coverage: dict[str, Any],
    state: dict[str, Any] | None,
) -> dict[str, Any]:
    """Assemble one library shelf item with its coverage and reading progress."""
    data = entry.to_dict()
    data["coverage"] = coverage
    resolved_state = state or {}
    data["progress"] = {
        "position": resolved_state.get("position", 0.0),
        "completed": bool(resolved_state.get("completed_at")),
        "completed_at": resolved_state.get("completed_at"),
        "last_opened_at": resolved_state.get("last_opened_at"),
        "seconds_spent": resolved_state.get("seconds_spent", 0),
    }
    return data


def _markdown_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return [p for p in sorted(directory.glob("*.md")) if not p.name.lower().startswith("readme")]


def _safe_parse(path: Path) -> Iterable[Article]:
    try:
        return parse_file(path)
    except Exception as exc:  # a malformed file must not sink the library
        log.warning("failed to parse %s: %s: %s", path.name, type(exc).__name__, exc)
        return []
