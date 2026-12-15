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
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .diglot import Article, parse_file
from .languages import DEFAULT_PAIR, LanguagePair, get_pair_or_default
from . import registers, vocab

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
    # The file this article was read from, when there was one. Kept so a lesson
    # can be exported byte-for-byte as its author wrote it: regenerating from the
    # parsed model would be canonical but lossy, and a shareable file should be
    # the author's words rather than this app's rendering of them.
    path: Path | None = None
    # The register, computed once. Inferring it scans the article's text with a
    # dozen patterns, and the shelf is rendered on the app's most-visited page --
    # the same guess was being made twice per article per visit. Not part of the
    # entry's identity, so it stays out of equality and repr.
    _register: tuple[str, bool] | None = field(default=None, compare=False, repr=False)

    def register(self) -> tuple[str, bool]:
        """The register to show, and whether it was inferred rather than declared."""
        if self._register is None:
            self._register = registers.effective(self.article)
        return self._register

    def to_dict(self, *, with_blocks: bool = False) -> dict[str, Any]:
        data = self.article.to_dict(with_blocks=with_blocks)
        data["imported"] = self.imported
        pair = get_pair_or_default(getattr(self.article, "language_pair", None))
        ratio = data["stats"].get("target_ratio", data["stats"]["spanish_ratio"])
        shelf, description = shelf_for(ratio, pair=pair)
        data["shelf"] = shelf
        data["shelf_description"] = description
        data["focus_count"] = len(self.article.focus_pairs())
        register, inferred = self.register()
        data["register"] = register
        data["register_inferred"] = inferred
        data["register_label"] = registers.label(register)
        data["register_blurb"] = registers.describe(register, pair=pair)
        return data


class Library:
    """Loads and holds every article, from both the corpus and the imports."""

    def __init__(
        self, corpus_dir: Path, library_dir: Path, *, pair_id: str = DEFAULT_PAIR.id
    ) -> None:
        self.corpus_dir = corpus_dir
        self.library_dir = library_dir
        self.pair_id = pair_id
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
        self._coverage: dict[tuple[int, int, str], dict[str, Any]] = {}

    # -- loading ---------------------------------------------------------- #

    def refresh(self) -> None:
        with self._lock:
            entries: dict[str, LibraryEntry] = {}
            seen_paths: set[Path] = set()
            changed = not self._loaded

            def load_dir(directory: Path, *, imported: bool) -> None:
                nonlocal changed
                for path in _markdown_files(directory):
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    seen_paths.add(path)
                    file_key = (st.st_mtime_ns, st.st_size, self.pair_id)
                    cached = self._file_cache.get(path)
                    if cached is not None and cached[0] == file_key:
                        articles = cached[1]
                    else:
                        articles = list(_safe_parse(path))
                        self._file_cache[path] = (file_key, articles)
                        changed = True
                    for article in articles:
                        if not imported and article.slug in entries:
                            continue
                        prev = self._entries.get(article.slug)
                        if (
                            prev is not None
                            and prev.article is article
                            and prev.imported == imported
                            and prev.path == path
                        ):
                            entries[article.slug] = prev
                        else:
                            entries[article.slug] = LibraryEntry(
                                article, imported=imported, path=path
                            )
                            changed = True

            load_dir(self.corpus_dir, imported=False)
            load_dir(self.library_dir, imported=True)

            stale_paths = [p for p in self._file_cache if p not in seen_paths]
            for stale in stale_paths:
                del self._file_cache[stale]
                changed = True

            if set(entries) != set(self._entries):
                changed = True

            self._entries = entries
            self._loaded = True
            if changed:
                self._coverage.clear()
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

    def __len__(self) -> int:
        self._ensure()
        with self._lock:
            return len(self._entries)

    def add_article(self, slug: str, article: Article, *, imported: bool = True,
                    path: Path | None = None) -> None:
        """Register an article that was just written to disk."""
        with self._lock:
            self._entries[slug] = LibraryEntry(article, imported=imported, path=path)
            self._loaded = True
            self._coverage.clear()
            self.revision += 1

    # -- derived views ---------------------------------------------------- #

    def coverage(
        self,
        article: Article,
        deck: list[dict[str, Any]],
        *,
        sig: int | None = None,
        known_stems: set[str] | None = None,
        known_norm: set[str] | None = None,
    ) -> dict[str, Any]:
        """How much of an article the learner already has."""
        deck_sig = deck_signature(deck) if sig is None else sig
        with self._lock:
            rev = self.revision
            key = (rev, deck_sig, article.slug)
            hit = self._coverage.get(key)
        if hit is not None:
            return hit
        result = self._measure_coverage(
            article, deck, known_stems=known_stems, known_norm=known_norm
        )
        with self._lock:
            # Evict stale revisions/deck signatures so the cache stays bounded.
            if len(self._coverage) >= 512:
                self._coverage = {
                    k: v for k, v in self._coverage.items() if k[0] == self.revision and k[1] == deck_sig
                }
            self._coverage[(rev, deck_sig, article.slug)] = result
        return result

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

    def coverage_ratios(
        self, entries: Iterable[LibraryEntry], deck: list[dict[str, Any]], *, sig: int | None = None
    ) -> dict[str, float]:
        """Compute token coverage ratios for multiple entries, reusing stems once per pair."""
        deck_sig = deck_signature(deck) if sig is None else sig
        stems_by_pair: dict[str, set[str]] = {}
        known_norm: set[str] | None = None
        ratios: dict[str, float] = {}
        with self._lock:
            rev = self.revision
        for entry in entries:
            art = entry.article
            with self._lock:
                hit = self._coverage.get((rev, deck_sig, art.slug))
            if hit is not None:
                ratios[art.slug] = hit["text"]["token_ratio"]
                continue
            pair = get_pair_or_default(getattr(art, "language_pair", None))
            if pair.id not in stems_by_pair:
                stems_by_pair[pair.id] = vocab.known_stems(deck, pair=pair)
            if known_norm is None:
                known_norm = _normalise_deck(deck)
            cov = self.coverage(
                art, deck, sig=deck_sig, known_stems=stems_by_pair[pair.id], known_norm=known_norm
            )
            ratios[art.slug] = cov["text"]["token_ratio"]
        return ratios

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
        self, deck: list[dict[str, Any]], progress: dict[str, dict[str, Any]],
        *, pair_id: str | None = None,
    ) -> list[dict[str, Any]]:
        self._ensure()
        entries = self.all(pair_id=pair_id)
        counts = self.passages_per_file(entries)
        sig = deck_signature(deck)
        stems_by_pair: dict[str, set[str]] = {}
        known_norm: set[str] | None = None
        with self._lock:
            rev = self.revision
        out: list[dict[str, Any]] = []
        for entry in entries:
            data = entry.to_dict()
            art = entry.article
            with self._lock:
                cov = self._coverage.get((rev, sig, art.slug))
            if cov is None:
                pair = get_pair_or_default(getattr(art, "language_pair", None))
                if pair.id not in stems_by_pair:
                    stems_by_pair[pair.id] = vocab.known_stems(deck, pair=pair)
                if known_norm is None:
                    known_norm = _normalise_deck(deck)
                cov = self.coverage(
                    art, deck, sig=sig, known_stems=stems_by_pair[pair.id], known_norm=known_norm
                )
            data["coverage"] = cov
            data["register_editable"] = counts.get(str(entry.path or ""), 1) == 1
            state = progress.get(art.slug) or {}
            data["progress"] = {
                "position": state.get("position", 0.0),
                "completed": bool(state.get("completed_at")),
                "completed_at": state.get("completed_at"),
                "last_opened_at": state.get("last_opened_at"),
                "seconds_spent": state.get("seconds_spent", 0),
            }
            out.append(data)
        return out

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


def _head(term: str) -> str:
    """The first word of a phrase, used as a looser match key."""
    return re.split(r"[\s/,(]", term.strip(), maxsplit=1)[0]


# `vocab.head_word` under a name that reads better at the call site above.
vocab_head = _head


def _normalise_term(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _normalise_deck(deck: Iterable[dict[str, Any]]) -> set[str]:
    known_norm = {_normalise_term(w.get("term") or "") for w in deck}
    known_norm |= {_normalise_term(w.get("lemma") or "") for w in deck}
    known_norm.discard("")
    return known_norm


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
