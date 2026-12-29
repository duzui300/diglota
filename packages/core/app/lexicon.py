"""Read-only SQLite offline lexicon reader per language pair.

Provides instant, zero-dependency offline dictionary lookups using Python's
standard library ``sqlite3`` module. Each language pair maps to an optional
compact SQLite database (e.g. ``lexicons/en-es.db``) opened in read-only URI
mode (``?mode=ro``) so concurrent requests never lock or mutate files inside
PyInstaller's ``sys._MEIPASS`` extraction directory.

Lookup order inside a pair lexicon:
1. Exact folded surface form (``folded``)
2. Exact folded lemma (``lemma_folded``)
3. Inflection-guarded stem match (``stem`` + ``LanguageProfile.is_inflection``)

If no database file exists for a language pair, lookups gracefully return
``None`` without raising errors.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

from .glossary.models import Entry
from .languages import LanguagePair, LanguageProfile, canonical_pair_id
from .languages.morphology import (
    EMPTY_LEXICON_RULES,
    LexiconMorphologyRules,
    NounInflectionGuard,
    VerbInflectionGuard,
)
from .languages.segmenters import (
    _HAN_FULL_RE,
    _JA_FALLBACK_KANJI_WORDS,
    _SHARED_SINO_JA_WORDS,
    _ZH_FALLBACK_WORDS,
    HanVocabProvider,
    HanVocabSet,
    build_han_vocab_set,
)

log = logging.getLogger("diglot.lexicon")

_PUNCT_STRIP = " \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-«»「」『』()。"
_SQLITE_IN_BATCH = 400


def _clean_term(term: str) -> str:
    stripped = (term or "").strip()
    cleaned = stripped.strip(_PUNCT_STRIP)
    return cleaned or stripped


def _normalize_lookup_terms(terms: Iterable[str], target: LanguageProfile) -> dict[str, str]:
    folded_to_raw: dict[str, str] = {}
    for raw in terms:
        cleaned = _clean_term(raw)
        if not cleaned:
            continue
        folded = target.fold(cleaned)
        if folded and folded not in folded_to_raw:
            folded_to_raw[folded] = cleaned
    return folded_to_raw


def _common_prefix_len(left: str, right: str) -> int:
    limit = min(len(left), len(right))
    idx = 0
    while idx < limit and left[idx] == right[idx]:
        idx += 1
    return idx


def _apply_orthographic_replacements(
    text: str, replacements: tuple[tuple[str, str], ...]
) -> str:
    for src, dst in replacements:
        text = text.replace(src, dst)
    return text


def _non_verb_tail_allowed(t_tail: str, f_tail: str, rules: LexiconMorphologyRules) -> bool:
    if len(t_tail) == 1 and t_tail in rules.non_verb_single_char_tails:
        return True
    for pair in rules.non_verb_tail_pairs:
        if t_tail != pair.head_tail:
            continue
        if pair.prefix_match and f_tail.startswith(pair.form_tail):
            return True
        if not pair.prefix_match and f_tail == pair.form_tail:
            return True
    return False


def _noun_guard_allows(head: str, f_tail: str, guard: NounInflectionGuard) -> bool:
    if head[-1] in guard.vowel_chars:
        return f_tail in guard.vowel_end_tails
    if f_tail in guard.consonant_end_tails:
        return True
    return (
        f_tail in guard.feminine_tails
        and len(head) >= guard.feminine_min_head_len
        and head.endswith(guard.feminine_head_suffixes)
    )


def _verb_guard_allows(head: str, form: str, guard: VerbInflectionGuard) -> bool:
    if not guard.infinitive_suffixes or len(head) > guard.max_head_len:
        return True
    for suffix in guard.infinitive_suffixes:
        if head.endswith(suffix) and form == head[: -len(suffix)] + guard.disallowed_form_suffix:
            return False
    return True


def _has_pos_guard_rules(rules: LexiconMorphologyRules) -> bool:
    return bool(
        rules.non_verb_single_char_tails
        or rules.non_verb_tail_pairs
        or rules.noun_guard
        or rules.verb_guard
    )


def _non_verb_pos_compatible(
    head: str, t_tail: str, f_tail: str, pos: str, rules: LexiconMorphologyRules
) -> bool:
    if t_tail:
        return _non_verb_tail_allowed(t_tail, f_tail, rules)
    if pos == "noun" and rules.noun_guard is not None:
        return _noun_guard_allows(head, f_tail, rules.noun_guard)
    return True


def _stem_pos_compatible(raw: str, cand_text: str, pos: str, target: LanguageProfile) -> bool:
    """Reject cross-POS and unrelated stem collisions using declarative profile rules."""
    rules = target.lexicon_rules or EMPTY_LEXICON_RULES
    if not pos or not _has_pos_guard_rules(rules):
        return True
    f = _apply_orthographic_replacements(target.fold(raw).strip(), rules.orthographic_replacements)
    t = _apply_orthographic_replacements(target.fold(cand_text).strip(), rules.orthographic_replacements)
    if not f or not t or f == t:
        return True
    cpl = _common_prefix_len(f, t)
    if pos != "verb":
        return _non_verb_pos_compatible(t, t[cpl:], f[cpl:], pos, rules)
    if rules.verb_guard is not None:
        return _verb_guard_allows(t, f, rules.verb_guard)
    return True


def _matching_candidate_texts(
    raw: str, candidate: sqlite3.Row, target: LanguageProfile
) -> list[str]:
    pos = str(candidate["pos"] or "").strip().lower()
    texts = [str(candidate["term"])]
    lemma = candidate["lemma"]
    if lemma and str(lemma) != texts[0]:
        texts.append(str(lemma))
    return [
        text
        for text in texts
        if target.is_inflection(raw, text) and _stem_pos_compatible(raw, text, pos, target)
    ]


def _matches_inflection(raw: str, candidate: sqlite3.Row, target: LanguageProfile) -> bool:
    return bool(_matching_candidate_texts(raw, candidate, target))


def _best_stem_candidate(
    raw: str, candidates: list[sqlite3.Row], target: LanguageProfile
) -> sqlite3.Row | None:
    """Select the morphologically closest valid stem candidate, breaking ties by SQL order."""
    raw_lower = raw.strip().lower()
    raw_folded = target.fold(raw).strip()
    best_row: sqlite3.Row | None = None
    best_key: tuple[int, int, int, int, int] | None = None
    for order_idx, candidate in enumerate(candidates):
        valid_texts = _matching_candidate_texts(raw, candidate, target)
        for text in valid_texts:
            cand_lower = text.strip().lower()
            cand_folded = target.fold(text).strip()
            rank_key = (
                0 if (raw_lower.startswith(cand_lower) or cand_lower.startswith(raw_lower)) else 1,
                0 if (raw_folded.startswith(cand_folded) or cand_folded.startswith(raw_folded)) else 1,
                -_common_prefix_len(raw_folded, cand_folded),
                abs(len(raw_folded) - len(cand_folded)),
                order_idx,
            )
            if best_key is None or rank_key < best_key:
                best_key = rank_key
                best_row = candidate
    return best_row


def _strip_proclitic(text: str, target: LanguageProfile) -> str | None:
    """Strip a profile-configured leading proclitic (e.g. French ``l'``, ``d'``)."""
    proclitics = (getattr(target, "stem_rules", None) or {}).get("strip_proclitics")
    if not proclitics:
        return None
    normalized = text.replace("’", "'")
    folded_norm = target.fold(normalized)
    for prefix in proclitics:
        if prefix and folded_norm.startswith(prefix) and len(normalized) > len(prefix):
            return normalized[len(prefix) :]
    return None


def _select_surface_row(
    rows: list[sqlite3.Row], surface: str, *, column: str = "folded"
) -> sqlite3.Row:
    """Prefer exact accent/case surface matches before falling back to frequency rank."""
    target_exact = surface.strip()
    target_lower = target_exact.lower()
    if column == "lemma_folded":
        for row in rows:
            val = str(row["lemma"] or row["term"]).strip()
            if val == target_exact:
                return row
        for row in rows:
            val = str(row["lemma"] or row["term"]).strip().lower()
            if val == target_lower:
                return row
    for row in rows:
        val = str(row["term"]).strip()
        if val == target_exact:
            return row
    for row in rows:
        val = str(row["term"]).strip().lower()
        if val == target_lower:
            return row
    return rows[0]


def _singular_candidates(cleaned: str, target: LanguageProfile) -> list[tuple[str, str]]:
    """Generate regular plural-to-singular ``(folded, surface)`` probe candidates."""
    rules = target.lexicon_rules or EMPTY_LEXICON_RULES
    if not rules.plural_rules:
        return []
    surface = cleaned.strip()
    surf_lower = surface.lower()
    folded = target.fold(surface)
    min_len = target.min_word_length
    candidates: list[tuple[str, str]] = []
    for rule in rules.plural_rules:
        probe = folded if rule.match_folded else surf_lower
        strip = rule.strip_len if rule.strip_len is not None else len(rule.suffix)
        if probe.endswith(rule.suffix) and len(folded) - strip + len(rule.replacement) >= min_len:
            candidates.append((folded[:-strip] + rule.replacement, surface[:-strip] + rule.replacement))
    return candidates


def _read_han_db_terms(db_path: Path, bucket: set[str]) -> None:
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            for term, lemma in conn.execute("SELECT term, lemma FROM entries"):
                for cand in (term, lemma):
                    if cand and len(cand) >= 2 and _HAN_FULL_RE.match(cand):
                        bucket.add(cand)
    except sqlite3.Error as exc:
        log.warning("unable to load Han vocabulary from %s: %s", db_path, exc)


@functools.lru_cache(maxsize=8)
def _load_han_vocab_cached(lexicons_dir: str) -> HanVocabSet:
    base = Path(lexicons_dir)
    loaded: dict[str, set[str]] = {
        "*-zh.db": set(_ZH_FALLBACK_WORDS),
        "*-ja.db": set(_JA_FALLBACK_KANJI_WORDS),
    }
    if base.is_dir():
        for pattern, bucket in loaded.items():
            for db_path in sorted(base.glob(pattern)):
                _read_han_db_terms(db_path, bucket)
    return build_han_vocab_set(
        loaded["*-zh.db"],
        loaded["*-ja.db"],
        shared_words=_SHARED_SINO_JA_WORDS,
    )


def load_han_vocab_set(lexicons_dir: Path | str) -> HanVocabSet:
    """Load Chinese and Japanese Han compounds from ``lexicons_dir`` into a :class:`HanVocabSet`."""
    return _load_han_vocab_cached(str(Path(lexicons_dir).resolve()))


def make_han_vocab_provider(lexicons_dir: Path | str) -> HanVocabProvider:
    """Return a cached :class:`HanVocabProvider` backed by SQLite lexicons in ``lexicons_dir``."""
    resolved = str(Path(lexicons_dir).resolve())

    def _provide() -> HanVocabSet:
        return _load_han_vocab_cached(resolved)

    return _provide


_OPTIONAL_ENTRY_COLS = ("reading", "hanja", "ipa", "pronunciation_note")


def _row_to_entry(row: sqlite3.Row, available_optional: tuple[str, ...] = ()) -> Entry:
    kwargs: dict[str, str | None] = {}
    for col in available_optional:
        val = row[col]
        kwargs[col] = str(val) if val else None
    return Entry(
        term=str(row["term"]),
        gloss=str(row["gloss"]),
        source="lexicon",
        lemma=str(row["lemma"]) if row["lemma"] else None,
        pos=str(row["pos"]) if row["pos"] else None,
        reading=kwargs.get("reading"),
        hanja=kwargs.get("hanja"),
        ipa=kwargs.get("ipa"),
        pronunciation_note=kwargs.get("pronunciation_note"),
    )


class PairLexicon:
    """Thread-safe read-only SQLite reader for a single language-pair lexicon."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._lock = threading.RLock()
        uri = f"{self.path.as_uri()}?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        table_cols = {
            str(row["name"])
            for row in self._conn.execute("PRAGMA table_info(entries)").fetchall()
        }
        self._optional_cols: tuple[str, ...] = tuple(
            col for col in _OPTIONAL_ENTRY_COLS if col in table_cols
        )
        self._select_cols: str = ", ".join(("term", "gloss", "lemma", "pos", *self._optional_cols))

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def lookup(self, term: str, *, pair: LanguagePair) -> Entry | None:
        """Resolve a single term through the shared 5-stage lexicon lookup pipeline."""
        cleaned = _clean_term(term)
        if not cleaned:
            return None
        folded = pair.target.fold(cleaned)
        if not folded:
            return None
        return self.lookup_many((cleaned,), pair=pair).get(f"w:{folded}")

    def lookup_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve terms for article-scoped browser preloading.

        Returns a mapping of ``"w:<folded>"`` -> :class:`Entry` for every term
        that matched the lexicon.
        """
        target = pair.target
        folded_to_raw = _normalize_lookup_terms(terms, target)
        if not folded_to_raw:
            return {}

        hits: dict[str, Entry] = {}
        remaining = dict(folded_to_raw)

        with self._lock:
            # 1. Exact folded surface form
            self._batch_query_column("folded", remaining, hits)
            # 2. Exact folded lemma
            if remaining:
                self._batch_query_column("lemma_folded", remaining, hits)
            # 2b. Proclitic-stripped folded surface/lemma (e.g. French l'eau, d'été)
            if remaining:
                self._batch_query_proclitics(remaining, hits, target)
            # 2c. Regular plural-to-singular reductions before stem fallback
            if remaining:
                self._batch_query_singulars(remaining, hits, target)
            # 3. Inflection-guarded stem matches ranked by morphological closeness
            if remaining:
                self._batch_query_stems(remaining, hits, target)
        return hits

    def _batch_query_proclitics(
        self,
        remaining: dict[str, str],
        hits: dict[str, Entry],
        target: LanguageProfile,
    ) -> None:
        bare_to_originals: dict[str, list[str]] = {}
        bare_remaining: dict[str, str] = {}
        for folded, raw in remaining.items():
            bare_surface = _strip_proclitic(raw, target)
            if not bare_surface:
                continue
            bare_folded = target.fold(bare_surface)
            if bare_folded:
                bare_to_originals.setdefault(bare_folded, []).append(folded)
                bare_remaining.setdefault(bare_folded, bare_surface)
        if not bare_to_originals:
            return

        bare_hits: dict[str, Entry] = {}
        self._batch_query_column("folded", bare_remaining, bare_hits)
        if bare_remaining:
            self._batch_query_column("lemma_folded", bare_remaining, bare_hits)
        for bare_key, entry in bare_hits.items():
            for orig_folded in bare_to_originals.get(bare_key[2:], ()):
                if orig_folded in remaining:
                    hits[f"w:{orig_folded}"] = entry
                    remaining.pop(orig_folded, None)

    def _batch_query_singulars(
        self,
        remaining: dict[str, str],
        hits: dict[str, Entry],
        target: LanguageProfile,
    ) -> None:
        # Probe singular candidates in priority order (e.g. -s before -es before -ces->-z)
        per_orig: dict[str, list[tuple[str, str]]] = {}
        all_sing_surfaces: dict[str, str] = {}
        for folded, raw in remaining.items():
            surfaces = [raw]
            bare_surface = _strip_proclitic(raw, target)
            if bare_surface:
                surfaces.append(bare_surface)
            cands: list[tuple[str, str]] = []
            for surf in surfaces:
                cands.extend(_singular_candidates(surf, target))
            if cands:
                per_orig[folded] = cands
                for sing_folded, sing_surface in cands:
                    all_sing_surfaces.setdefault(sing_folded, sing_surface)
        if not all_sing_surfaces:
            return

        sing_remaining = dict(all_sing_surfaces)
        sing_hits: dict[str, Entry] = {}
        self._batch_query_column("folded", sing_remaining, sing_hits)
        if sing_remaining:
            self._batch_query_column("lemma_folded", sing_remaining, sing_hits)

        for orig_folded, cands in per_orig.items():
            if orig_folded not in remaining:
                continue
            for sing_folded, _sing_surface in cands:
                hit = sing_hits.get(f"w:{sing_folded}")
                if hit is not None:
                    hits[f"w:{orig_folded}"] = hit
                    remaining.pop(orig_folded, None)
                    break

    def _batch_query_stems(
        self,
        remaining: dict[str, str],
        hits: dict[str, Entry],
        target: LanguageProfile,
    ) -> None:
        raw_irregulars = (target.stem_rules or {}).get("irregulars")
        irregulars = raw_irregulars if isinstance(raw_irregulars, dict) else None
        stem_map: dict[str, list[tuple[str, str]]] = {}
        for folded, raw in remaining.items():
            stem = target.stem(raw)
            is_irregular = bool(stem) and irregulars is not None and irregulars.get(folded) == stem
            if len(stem) >= target.min_stem_length or is_irregular:
                stem_map.setdefault(stem, []).append((folded, raw))

        stems = list(stem_map.keys())
        for col in ("folded", "lemma_folded", "stem"):
            active_stems = [
                s for s in stems if any(f"w:{folded}" not in hits for folded, _raw in stem_map[s])
            ]
            if not active_stems:
                break
            for start in range(0, len(active_stems), _SQLITE_IN_BATCH):
                chunk = active_stems[start : start + _SQLITE_IN_BATCH]
                placeholders = ",".join("?" for _ in chunk)
                rows = self._conn.execute(
                    f"SELECT {self._select_cols}, {col} AS match_key FROM entries "
                    f"WHERE {col} IN ({placeholders}) ORDER BY freq_rank ASC, id ASC",
                    chunk,
                ).fetchall()
                by_key: dict[str, list[sqlite3.Row]] = {}
                for row in rows:
                    by_key.setdefault(str(row["match_key"]), []).append(row)
                for stem_key in chunk:
                    candidates = by_key.get(stem_key)
                    if candidates:
                        self._match_stem_candidates(stem_map[stem_key], candidates, target, hits)

    def _match_stem_candidates(
        self,
        forms: list[tuple[str, str]],
        candidates: list[sqlite3.Row],
        target: LanguageProfile,
        hits: dict[str, Entry],
    ) -> None:
        for folded, raw in forms:
            key = f"w:{folded}"
            if key in hits:
                continue
            best = _best_stem_candidate(raw, candidates, target)
            if best is not None:
                hits[key] = _row_to_entry(best, self._optional_cols)

    def _batch_query_column(
        self,
        column: str,
        remaining: dict[str, str],
        hits: dict[str, Entry],
    ) -> None:
        keys = list(remaining.keys())
        for start in range(0, len(keys), _SQLITE_IN_BATCH):
            chunk = keys[start : start + _SQLITE_IN_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT {self._select_cols}, {column} AS match_key FROM entries "
                f"WHERE {column} IN ({placeholders}) ORDER BY freq_rank ASC, id ASC",
                chunk,
            ).fetchall()
            by_key: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                by_key.setdefault(str(row["match_key"]), []).append(row)
            for match_key, group in by_key.items():
                surface = remaining.get(match_key)
                if surface is not None:
                    best = _select_surface_row(group, surface, column=column)
                    hits[f"w:{match_key}"] = _row_to_entry(best, self._optional_cols)
                    remaining.pop(match_key, None)


class LexiconManager:
    """Resolves per-pair SQLite lexicons from override and bundled directories."""

    def __init__(self, bundled_dir: Path, override_dir: Path | None = None) -> None:
        self.bundled_dir = Path(bundled_dir)
        self.override_dir = Path(override_dir) if override_dir is not None else None
        self._lock = threading.RLock()
        self._readers: dict[str, tuple[Path, int, PairLexicon]] = {}

    def db_path_for(self, pair_id: str) -> Path | None:
        """Return the highest-priority existing ``.db`` path for ``pair_id``."""
        canonical = canonical_pair_id(pair_id)
        candidates: list[Path] = []
        if self.override_dir is not None:
            candidates.append(self.override_dir / f"{canonical}.db")
        candidates.append(self.bundled_dir / f"{canonical}.db")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    def get(self, pair_id: str) -> PairLexicon | None:
        """Return a cached read-only :class:`PairLexicon`, or ``None`` if absent."""
        canonical = canonical_pair_id(pair_id)
        path = self.db_path_for(canonical)
        if path is None:
            with self._lock:
                old = self._readers.pop(canonical, None)
                if old is not None:
                    old[2].close()
            return None

        try:
            resolved = path.resolve()
            mtime_ns = resolved.stat().st_mtime_ns
        except OSError:
            return None

        with self._lock:
            cached = self._readers.get(canonical)
            if cached is not None and cached[0] == resolved and cached[1] == mtime_ns:
                return cached[2]
            if cached is not None:
                cached[2].close()
                self._readers.pop(canonical, None)
            try:
                reader = PairLexicon(resolved)
            except sqlite3.Error as exc:
                log.warning("unable to open lexicon %s: %s", resolved, exc)
                return None
            self._readers[canonical] = (resolved, mtime_ns, reader)
            return reader

    def lookup(self, term: str, *, pair: LanguagePair) -> Entry | None:
        """Look up ``term`` in the pair's lexicon, returning ``None`` on miss or missing DB."""
        reader = self.get(pair.id)
        if reader is None:
            return None
        try:
            return reader.lookup(term, pair=pair)
        except sqlite3.Error as exc:
            log.warning("lexicon lookup failed for %s (%r): %s", pair.id, term, exc)
            return None

    def lookup_many(self, terms: Iterable[str], *, pair: LanguagePair) -> dict[str, Entry]:
        """Batch-resolve ``terms`` for ``pair``; returns ``{}`` when no DB is present."""
        reader = self.get(pair.id)
        if reader is None:
            return {}
        try:
            return reader.lookup_many(terms, pair=pair)
        except sqlite3.Error as exc:
            log.warning("lexicon batch lookup failed for %s: %s", pair.id, exc)
            return {}

    def close(self) -> None:
        with self._lock:
            for _, _, reader in self._readers.values():
                reader.close()
            self._readers.clear()
