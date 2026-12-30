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
from .diglot.corpus import FileIndexResult, IndexedArticleMeta, scan_file_index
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


@dataclass(frozen=True)
class _IndexedFile:
    path: Path
    file_key: tuple[int, int, str]
    imported: bool
    entries: tuple[IndexedArticleMeta, ...]


@dataclass(frozen=True)
class _IndexedSlug:
    slug: str
    language_pair: str
    imported: bool
    path: Path | None
    file_key: tuple[int, int, str] | None = None


@dataclass
class _ScanState:
    pair_id: str
    eager_parse: bool
    prev_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]]
    prev_file_index: dict[Path, _IndexedFile]
    prev_entries: dict[str, LibraryEntry]
    entries: dict[str, LibraryEntry]
    new_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]]
    new_file_index: dict[Path, _IndexedFile]
    slug_index: dict[str, _IndexedSlug]
    seen_paths: set[Path]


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
        # Lightweight frontmatter index keyed by path and canonical slug.
        self._file_index: dict[Path, _IndexedFile] = {}
        self._slug_index: dict[str, _IndexedSlug] = {}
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
                prev_file_index = dict(self._file_index)
                prev_entries = dict(self._entries)
                prev_loaded = self._loaded
                pair_id = self.pair_id
                start_revision = self.revision

            state = _ScanState(
                pair_id=pair_id,
                eager_parse=prev_loaded,
                prev_file_cache=prev_file_cache,
                prev_file_index=prev_file_index,
                prev_entries=prev_entries,
                entries={},
                new_file_cache={},
                new_file_index={},
                slug_index={},
                seen_paths=set(),
            )
            changed = not prev_loaded
            changed = _scan_directory(self.corpus_dir, imported=False, state=state) or changed
            changed = _scan_directory(self.library_dir, imported=True, state=state) or changed

            if any(p not in state.seen_paths for p in prev_file_index):
                changed = True

            with self._lock:
                _merge_concurrent_hydrations(
                    live_file_cache=self._file_cache,
                    new_file_cache=state.new_file_cache,
                    new_file_index=state.new_file_index,
                    slug_index=state.slug_index,
                    entries=state.entries,
                )
                if state.slug_index != self._slug_index or self.revision != start_revision:
                    changed = True
                self._entries = state.entries
                self._file_cache = state.new_file_cache
                self._file_index = state.new_file_index
                self._slug_index = state.slug_index
                self._loaded = True
                if changed:
                    self._coverage_cache.clear()
                    self.revision += 1

    def _ensure(self) -> None:
        if not self._loaded:
            self.refresh()

    def _hydrate_paths(self, targets: list[tuple[Path, tuple[int, int, str], bool]]) -> None:
        for path, file_key, imported in targets:
            articles = list(_safe_parse(path))
            with self._lock:
                self._commit_hydrated_file(path, file_key, imported, articles)

    def _commit_hydrated_file(
        self,
        path: Path,
        file_key: tuple[int, int, str],
        imported: bool,
        articles: list[Article],
    ) -> None:
        current = self._file_index.get(path)
        if current is None or current.file_key != file_key:
            return
        self._file_cache[path] = (file_key, articles)
        parsed_slugs: set[str] = set()
        for article in articles:
            parsed_slugs.add(article.slug)
            indexed = self._slug_index.get(article.slug)
            if indexed is not None and indexed.path == path:
                self._entries[article.slug] = LibraryEntry(article, imported=imported, path=path)
        stale_slugs = [
            slug
            for slug, meta in self._slug_index.items()
            if meta.path == path and slug not in parsed_slugs
        ]
        for slug in stale_slugs:
            self._slug_index.pop(slug, None)
            self._entries.pop(slug, None)
        actual_metas = tuple(IndexedArticleMeta(slug=a.slug, language_pair=a.language_pair) for a in articles)
        self._file_index[path] = _IndexedFile(
            path=path, file_key=file_key, imported=imported, entries=actual_metas
        )

    # -- access ----------------------------------------------------------- #

    def all(self, *, pair_id: str | None = None) -> list[LibraryEntry]:
        self._ensure()
        with self._lock:
            targets = _pending_hydration_targets(self._slug_index, self._entries, pair_id=pair_id)
        if targets:
            self._hydrate_paths(targets)
        with self._lock:
            entries = [
                self._entries[slug]
                for slug, meta in self._slug_index.items()
                if (not pair_id or meta.language_pair == pair_id) and slug in self._entries
            ]
        return sorted(
            entries,
            key=lambda e: (e.article.stats().get("target_ratio", e.article.stats()["spanish_ratio"]), e.article.title),
        )

    def get(self, slug: str) -> LibraryEntry | None:
        self._ensure()
        with self._lock:
            entry = self._entries.get(slug)
            if entry is not None:
                return entry
            meta = self._slug_index.get(slug)
            if meta is None or meta.path is None or meta.file_key is None:
                return None
            target = (meta.path, meta.file_key, meta.imported)
        self._hydrate_paths([target])
        with self._lock:
            return self._entries.get(slug)

    def slugs(self) -> list[str]:
        self._ensure()
        with self._lock:
            return list(self._slug_index)

    def starter_pair_ids(self) -> list[str]:
        """Sorted language-pair IDs that have at least one bundled starter corpus lesson."""
        self._ensure()
        with self._lock:
            return sorted(
                {
                    meta.language_pair.strip().lower()
                    for meta in self._slug_index.values()
                    if not meta.imported and meta.language_pair
                }
            )

    def __len__(self) -> int:
        self._ensure()
        with self._lock:
            return len(self._slug_index)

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
                file_key = (
                    (file_stat.st_mtime_ns, file_stat.st_size, self.pair_id)
                    if path is not None and file_stat is not None
                    else None
                )
                self._entries[slug] = LibraryEntry(article, imported=imported, path=path)
                self._slug_index[slug] = _IndexedSlug(
                    slug=slug,
                    language_pair=article.language_pair,
                    imported=imported,
                    path=path,
                    file_key=file_key,
                )
                if path is not None and file_key is not None:
                    self._file_cache[path] = (file_key, [article])
                    self._file_index[path] = _IndexedFile(
                        path=path,
                        file_key=file_key,
                        imported=imported,
                        entries=(IndexedArticleMeta(slug=slug, language_pair=article.language_pair),),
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
        if entries is None:
            with self._lock:
                paths = [meta.path for meta in self._slug_index.values() if meta.path is not None]
            for path in paths:
                key = str(path)
                counts[key] = counts.get(key, 0) + 1
            return counts
        for entry in entries:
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


def _pending_hydration_targets(
    slug_index: dict[str, _IndexedSlug],
    entries: dict[str, LibraryEntry],
    *,
    pair_id: str | None,
) -> list[tuple[Path, tuple[int, int, str], bool]]:
    seen: set[Path] = set()
    targets: list[tuple[Path, tuple[int, int, str], bool]] = []
    for meta in slug_index.values():
        if pair_id and meta.language_pair != pair_id:
            continue
        if meta.slug in entries or meta.path is None or meta.file_key is None or meta.path in seen:
            continue
        seen.add(meta.path)
        targets.append((meta.path, meta.file_key, meta.imported))
    return targets


def _register_hydrated_articles(
    path: Path,
    file_key: tuple[int, int, str],
    imported: bool,
    articles: list[Article],
    state: _ScanState,
) -> bool:
    changed = False
    state.new_file_cache[path] = (file_key, articles)
    metas = tuple(IndexedArticleMeta(slug=a.slug, language_pair=a.language_pair) for a in articles)
    state.new_file_index[path] = _IndexedFile(path=path, file_key=file_key, imported=imported, entries=metas)
    for article in articles:
        if not imported and article.slug in state.slug_index:
            continue
        state.slug_index[article.slug] = _IndexedSlug(
            slug=article.slug,
            language_pair=article.language_pair,
            imported=imported,
            path=path,
            file_key=file_key,
        )
        prev = state.prev_entries.get(article.slug)
        if prev is not None and prev.article is article and prev.imported == imported and prev.path == path:
            state.entries[article.slug] = prev
        else:
            state.entries[article.slug] = LibraryEntry(article, imported=imported, path=path)
            changed = True
    return changed


def _register_indexed_file(indexed: _IndexedFile, state: _ScanState) -> None:
    state.new_file_index[indexed.path] = indexed
    for meta in indexed.entries:
        if not indexed.imported and meta.slug in state.slug_index:
            continue
        state.slug_index[meta.slug] = _IndexedSlug(
            slug=meta.slug,
            language_pair=meta.language_pair,
            imported=indexed.imported,
            path=indexed.path,
            file_key=indexed.file_key,
        )
        if indexed.imported:
            state.entries.pop(meta.slug, None)


def _scan_single_file(path: Path, *, imported: bool, state: _ScanState) -> bool:
    try:
        st = path.stat()
    except OSError:
        return False
    state.seen_paths.add(path)
    file_key = (st.st_mtime_ns, st.st_size, state.pair_id)
    cached = state.prev_file_cache.get(path)
    if cached is not None and cached[0][:2] == file_key[:2]:
        return _register_hydrated_articles(path, file_key, imported, cached[1], state)
    prev_idx = state.prev_file_index.get(path)
    if prev_idx is not None and prev_idx.file_key[:2] == file_key[:2]:
        reused = _IndexedFile(path=path, file_key=file_key, imported=imported, entries=prev_idx.entries)
        _register_indexed_file(reused, state)
        return prev_idx.imported != imported
    if state.eager_parse:
        _register_hydrated_articles(path, file_key, imported, list(_safe_parse(path)), state)
        return True
    scan = _safe_scan_index(path)
    if scan.ambiguous:
        _register_hydrated_articles(path, file_key, imported, list(_safe_parse(path)), state)
        return True
    _register_indexed_file(_IndexedFile(path=path, file_key=file_key, imported=imported, entries=scan.entries), state)
    return True


def _scan_directory(directory: Path, *, imported: bool, state: _ScanState) -> bool:
    """Scan one markdown directory incrementally, returning whether any entry changed."""
    changed = False
    for path in _markdown_files(directory):
        if _scan_single_file(path, imported=imported, state=state):
            changed = True
    return changed


def _merge_concurrent_hydrations(
    *,
    live_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]],
    new_file_cache: dict[Path, tuple[tuple[int, int, str], list[Article]]],
    new_file_index: dict[Path, _IndexedFile],
    slug_index: dict[str, _IndexedSlug],
    entries: dict[str, LibraryEntry],
) -> None:
    """Preserve warm hydrations completed by concurrent readers during a refresh scan."""
    for path, (live_key, articles) in live_file_cache.items():
        if path in new_file_cache:
            continue
        indexed = new_file_index.get(path)
        if indexed is None or indexed.file_key[:2] != live_key[:2]:
            continue
        new_file_cache[path] = (indexed.file_key, articles)
        for article in articles:
            slug_meta = slug_index.get(article.slug)
            if slug_meta is not None and slug_meta.path == path and article.slug not in entries:
                entries[article.slug] = LibraryEntry(article, imported=indexed.imported, path=path)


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


def _safe_scan_index(path: Path) -> FileIndexResult:
    try:
        return scan_file_index(path)
    except Exception as exc:  # a malformed file must not sink the library
        log.warning("failed to index %s: %s: %s", path.name, type(exc).__name__, exc)
        return FileIndexResult(entries=())


def _safe_parse(path: Path) -> Iterable[Article]:
    try:
        return parse_file(path)
    except Exception as exc:  # a malformed file must not sink the library
        log.warning("failed to parse %s: %s: %s", path.name, type(exc).__name__, exc)
        return []
