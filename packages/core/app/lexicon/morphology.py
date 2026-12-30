"""Term normalization, morphology guards, proclitic stripping, and candidate ranking."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable

from ..languages import LanguageProfile
from ..languages.morphology import (
    EMPTY_LEXICON_RULES,
    LexiconMorphologyRules,
    NounInflectionGuard,
    VerbInflectionGuard,
)
from ..surface_aids import strip_surface_punctuation


def _clean_term(term: str) -> str:
    return strip_surface_punctuation(term)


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
    probe = head.split(" ", 1)[0] if " " in head and " " not in form else head
    if not guard.infinitive_suffixes or len(probe) > guard.max_head_len:
        return True
    for suffix in guard.infinitive_suffixes:
        if probe.endswith(suffix) and form == probe[: -len(suffix)] + guard.disallowed_form_suffix:
            return False
    return True


def _has_pos_guard_rules(rules: LexiconMorphologyRules) -> bool:
    return bool(
        rules.non_verb_single_char_tails
        or rules.non_verb_tail_pairs
        or rules.noun_guard
        or rules.verb_guard
        or rules.strict_non_verb_stem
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
    if pos not in rules.verbal_pos:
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


def _stem_rank_key(
    raw_lower: str,
    raw_folded: str,
    text: str,
    order_idx: int,
    target: LanguageProfile,
) -> tuple[int, int, int, int, int]:
    cand_lower = text.strip().lower()
    cand_folded = target.fold(text).strip()
    return (
        0 if (raw_lower.startswith(cand_lower) or cand_lower.startswith(raw_lower)) else 1,
        0 if (raw_folded.startswith(cand_folded) or cand_folded.startswith(raw_folded)) else 1,
        -_common_prefix_len(raw_folded, cand_folded),
        abs(len(raw_folded) - len(cand_folded)),
        order_idx,
    )


def _best_stem_candidate(
    raw: str, candidates: list[sqlite3.Row], target: LanguageProfile
) -> sqlite3.Row | None:
    """Select the morphologically closest valid stem candidate, breaking ties by SQL order."""
    raw_lower = raw.strip().lower()
    raw_folded = target.fold(raw).strip()
    best_row: sqlite3.Row | None = None
    best_key: tuple[int, int, int, int, int] | None = None
    for order_idx, candidate in enumerate(candidates):
        for text in _matching_candidate_texts(raw, candidate, target):
            rank_key = _stem_rank_key(raw_lower, raw_folded, text, order_idx, target)
            if best_key is None or rank_key < best_key:
                best_key = rank_key
                best_row = candidate
    return best_row


def _proclitic_list(target: LanguageProfile) -> tuple[str, ...]:
    stem_rules = target.stem_rules or {}
    return (*stem_rules.get("strip_proclitics", ()), *stem_rules.get("bare_proclitics", ()))


def _strip_proclitic(text: str, target: LanguageProfile) -> str | None:
    """Strip a profile-configured leading proclitic (e.g. French ``l'``, Arabic ``وب``/``ب``)."""
    proclitics = _proclitic_list(target)
    if not proclitics:
        return None
    normalized = text.replace("’", "'")
    folded_norm = target.fold(normalized)
    for prefix in proclitics:
        if prefix and folded_norm.startswith(prefix) and len(folded_norm) > len(prefix):
            return normalized[len(prefix) :] if normalized.lower().startswith(prefix) else folded_norm[len(prefix) :]
    return None


def _row_field_value(row: sqlite3.Row, *, use_lemma: bool) -> str:
    if use_lemma:
        return str(row["lemma"] or row["term"]).strip()
    return str(row["term"]).strip()


def _select_surface_row(
    rows: list[sqlite3.Row], surface: str, *, column: str = "folded"
) -> sqlite3.Row:
    """Prefer exact accent/case surface matches before falling back to frequency rank."""
    target_exact = surface.strip()
    target_lower = target_exact.lower()
    matchers: list[Callable[[sqlite3.Row], bool]] = []
    if column == "lemma_folded":
        matchers.extend(
            (
                lambda row: _row_field_value(row, use_lemma=True) == target_exact,
                lambda row: _row_field_value(row, use_lemma=True).lower() == target_lower,
            )
        )
    matchers.extend(
        (
            lambda row: _row_field_value(row, use_lemma=False) == target_exact,
            lambda row: _row_field_value(row, use_lemma=False).lower() == target_lower,
        )
    )
    for predicate in matchers:
        for row in rows:
            if predicate(row):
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
