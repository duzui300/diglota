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

import logging
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

from .glossary.models import Entry
from .languages import LanguagePair, LanguageProfile, canonical_pair_id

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


def _stem_pos_compatible(raw: str, cand_text: str, pos: str, target: LanguageProfile) -> bool:
    """Reject cross-POS and unrelated stem collisions on Latin-script headwords."""
    if target.script != "latin" or not pos:
        return True
    f = target.fold(raw).strip()
    t = target.fold(cand_text).strip()
    if target.code == "de":
        f = f.replace("ß", "ss")
        t = t.replace("ß", "ss")
    if not f or not t or f == t:
        return True
    cpl = _common_prefix_len(f, t)
    f_tail, t_tail = f[cpl:], t[cpl:]
    if pos != "verb":
        if t_tail:
            if not (
                (len(t_tail) == 1 and t_tail in "aeiou")
                or (t_tail == "z" and f_tail.startswith("c"))
                or (t_tail == "l" and f_tail == "ux")
                or (t_tail == "y" and f_tail == "ies")
                or (t_tail == "f" and f_tail.startswith("v"))
            ):
                return False
        elif pos == "noun" and target.code == "es":
            if t[-1] in "aeiou":
                if f_tail != "s":
                    return False
            elif f_tail != "es" and not (
                f_tail in ("a", "as")
                and len(t) >= 4
                and t.endswith(("or", "on", "ol", "an", "es"))
            ):
                return False
    elif (
        target.code == "es"
        and t.endswith(("er", "ir"))
        and f == t[:-2] + "a"
        and len(t) <= 5
    ):
        return False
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
    if target.script != "latin":
        return []
    surface = cleaned.strip()
    surf_lower = surface.lower()
    folded = target.fold(surface)
    min_len = target.min_word_length
    candidates: list[tuple[str, str]] = []
    if surf_lower.endswith("s") and len(folded) - 1 >= min_len:
        candidates.append((folded[:-1], surface[:-1]))
    if surf_lower.endswith("es") and len(folded) - 2 >= min_len:
        candidates.append((folded[:-2], surface[:-2]))
    if target.code == "es" and folded.endswith("ces") and len(folded) - 2 >= min_len:
        candidates.append((folded[:-3] + "z", surface[:-3] + "z"))
    if target.code == "fr":
        if folded.endswith("aux") and len(folded) - 1 >= min_len:
            candidates.append((folded[:-3] + "al", surface[:-3] + "al"))
        if folded.endswith(("aux", "eux", "oux")) and len(folded) - 1 >= min_len:
            candidates.append((folded[:-1], surface[:-1]))
    if target.code == "en" and folded.endswith("ies") and len(folded) - 2 >= min_len:
        candidates.append((folded[:-3] + "y", surface[:-3] + "y"))
    return candidates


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

    def _query_exact_column(
        self, column: str, folded_key: str, surface: str
    ) -> sqlite3.Row | None:
        rows = self._conn.execute(
            f"SELECT {self._select_cols} FROM entries "
            f"WHERE {column} = ? ORDER BY freq_rank ASC, id ASC",
            (folded_key,),
        ).fetchall()
        if not rows:
            return None
        return _select_surface_row(rows, surface, column=column)

    def lookup(self, term: str, *, pair: LanguagePair) -> Entry | None:
        """Resolve a single term against folded form, lemma, singulars, and guarded stem."""
        cleaned = _clean_term(term)
        if not cleaned:
            return None
        target = pair.target
        folded = target.fold(cleaned)
        if not folded:
            return None

        bare_surface = _strip_proclitic(cleaned, target)
        bare_folded = target.fold(bare_surface) if bare_surface else None
        key_pairs: list[tuple[str, str]] = [(folded, cleaned)]
        if bare_folded and bare_surface:
            key_pairs.append((bare_folded, bare_surface))

        with self._lock:
            for candidate_key, candidate_surface in key_pairs:
                row = self._query_exact_column("folded", candidate_key, candidate_surface)
                if row is not None:
                    return _row_to_entry(row, self._optional_cols)

            for candidate_key, candidate_surface in key_pairs:
                row = self._query_exact_column("lemma_folded", candidate_key, candidate_surface)
                if row is not None:
                    return _row_to_entry(row, self._optional_cols)

            for _candidate_key, candidate_surface in key_pairs:
                for sing_folded, sing_surface in _singular_candidates(candidate_surface, target):
                    for col in ("folded", "lemma_folded"):
                        row = self._query_exact_column(col, sing_folded, sing_surface)
                        if row is not None:
                            return _row_to_entry(row, self._optional_cols)

            stem = target.stem(cleaned)
            if len(stem) >= target.min_stem_length:
                for col in ("folded", "lemma_folded", "stem"):
                    rows = self._conn.execute(
                        f"SELECT {self._select_cols} FROM entries "
                        f"WHERE {col} = ? ORDER BY freq_rank ASC, id ASC",
                        (stem,),
                    ).fetchall()
                    best = _best_stem_candidate(cleaned, rows, target)
                    if best is not None:
                        return _row_to_entry(best, self._optional_cols)
        return None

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
        stem_map: dict[str, list[tuple[str, str]]] = {}
        for folded, raw in remaining.items():
            stem = target.stem(raw)
            if len(stem) >= target.min_stem_length:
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
