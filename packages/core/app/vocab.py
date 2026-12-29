"""Vocabulary measurement: how much of a text does the learner already know?

The number this module produces is the one that decides whether a text is worth
reading. Comprehension research puts the threshold for unassisted reading
somewhere around 95-98% of running words known; below that, a reader spends
their attention on decoding instead of on meaning. For a *diglot* the bar is
lower -- the English carries the sense -- but the same number tells you whether
the Spanish in a given article is a stretch or a wall.

Two things make this harder than a set intersection:

*   **Inflection.** The deck stores ``volverse``; the article says ``se vuelve``
    and ``me vuelvo``. Matching has to see through that, including the
    stem-changing verbs (o→ue, e→ie) that break naive prefix matching.
*   **Multi-word entries.** A saved ``se ponen de acuerdo`` is real vocabulary,
    but only the head word can be matched against a single token.

So matching is deliberately approximate, and the result is presented as an
estimate. Overcounting slightly is the right error to make: telling a learner
they know 90% of a text when they know 87% costs nothing, whereas telling them
they know 60% when they know 90% would stop them reading something they would
have enjoyed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .diglot import Article
from .languages import (
    DEFAULT_PAIR,
    LanguagePair,
    default_content_word,
    default_head_word,
    fold_text,
    get_pair_or_default,
    spanish_stem,
)

# Words too common to be worth counting as "vocabulary": auto-folded in
# ``app.languages.profiles`` so accented words like ``había`` and ``están`` match.
_FUNCTION_WORDS = DEFAULT_PAIR.target.folded_function_words

# Shortest stem worth comparing. Three, not four: stripping the ending from
# "lugar" leaves "lug" and from "quedar" leaves "quod", and both still
# distinguish the words they came from. The guard against noise is on the
# *source* word instead -- see `known_stems`.
MIN_STEM = DEFAULT_PAIR.target.min_stem_length
MIN_SOURCE = DEFAULT_PAIR.target.min_source_length

_STAGE_RANK: dict[str, int] = {
    "new": 0,
    "learning": 1,
    "young": 2,
    "mature": 3,
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _card_due_info(word: dict[str, Any], now: datetime) -> tuple[bool, datetime | None]:
    """Return ``(is_due, next_future_due_at)`` for a deck word."""
    if "due" in word and word["due"] is not None:
        return bool(word["due"]), None
    reps = _safe_int(word.get("reps"))
    lapses = _safe_int(word.get("lapses"))
    if reps <= 0 and lapses <= 0:
        return False, None
    due_at = word.get("due_at")
    if not due_at:
        return False, None
    try:
        parsed = datetime.fromisoformat(str(due_at))
    except ValueError:
        return False, None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if parsed <= now:
        return True, None
    return False, parsed


def is_card_due(word: dict[str, Any], now: datetime) -> bool:
    """Return True when a deck word is due for review at ``now``."""
    due, _ = _card_due_info(word, now)
    return due


_is_card_due = is_card_due


def _promote_stage(mapping: dict[str, str], key: str, stage: str) -> None:
    existing = mapping.get(key)
    if existing is None or _STAGE_RANK[stage] > _STAGE_RANK[existing]:
        mapping[key] = stage


def fold(text: str) -> str:
    """Lowercase and strip accents, so ``atención`` matches ``atencion``."""
    return fold_text(text)


def content_word(term: str, *, pair: LanguagePair | None = None) -> str:
    """The word in a phrase that carries the meaning."""
    if pair is not None:
        return pair.target.content_word(term)
    return default_content_word(term)


def stem(word: str, *, pair: LanguagePair | None = None) -> str:
    """Target-language stemmer (Spanish by default)."""
    if pair is not None:
        return pair.target.stem(word)
    return spanish_stem(word)


def head_word(term: str, *, pair: LanguagePair | None = None) -> str:
    """The first word of a possibly multi-word entry."""
    if pair is not None:
        return pair.target.head_word(term)
    return default_head_word(term)


def _distinct_word_values(word: dict[str, Any]) -> tuple[str, ...]:
    term = (word.get("term") or "").strip()
    lemma = (word.get("lemma") or "").strip()
    if term and lemma and lemma != term:
        return (term, lemma)
    if term:
        return (term,)
    if lemma:
        return (lemma,)
    return ()


def _word_forms_and_stems(value: str, target: Any) -> tuple[str, list[str], list[str]]:
    """Return ``(folded_value, extra_folded_lemmas, stems)`` for one term or lemma."""
    folded_value = target.fold(value)
    extra_lemmas: list[str] = []
    stems_out: list[str] = []
    head = target.head_word(value)
    content = target.content_word(value)
    seen_pieces: set[str] = set()
    for piece in (value, head, content):
        if not piece or piece in seen_pieces:
            continue
        seen_pieces.add(piece)
        folded_piece = folded_value if piece == value else target.fold(piece)
        if not folded_piece:
            continue
        if folded_piece != folded_value and folded_piece not in target.folded_function_words:
            extra_lemmas.append(folded_piece)
        if len(folded_piece) >= target.min_source_length:
            candidate = target.stem(piece)
            if len(candidate) >= target.min_stem_length:
                stems_out.append(candidate)
    return folded_value, extra_lemmas, stems_out


def known_stems(deck: Iterable[dict], *, pair: LanguagePair | None = None) -> set[str]:
    """Every stem the deck can recognise, from both the term and its lemma."""
    resolved = pair or DEFAULT_PAIR
    target = resolved.target
    out: set[str] = set()
    for word in deck:
        for value in _distinct_word_values(word):
            _, _, word_stems = _word_forms_and_stems(value, target)
            out.update(word_stems)
    return out


def known_stage_map_with_next_due(
    deck: Iterable[dict[str, Any]],
    pair: LanguagePair | None = None,
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any], datetime | None]:
    """Build ``known_stage_map()`` and return the earliest future ``due_at`` across non-new cards."""
    resolved = pair or DEFAULT_PAIR
    target = resolved.target
    ref_now = now or _utcnow()

    lemmas: dict[str, str] = {}
    stems: dict[str, str] = {}
    due_lemmas: set[str] = set()
    due_stems: set[str] = set()
    next_due_at: datetime | None = None

    for word in deck:
        raw_stage = str(word.get("stage") or "new").lower()
        stage = raw_stage if raw_stage in _STAGE_RANK else "new"
        due, future_due = _card_due_info(word, ref_now)
        if future_due is not None and (next_due_at is None or future_due < next_due_at):
            next_due_at = future_due

        for value in _distinct_word_values(word):
            folded_value, extra_lemmas, word_stems = _word_forms_and_stems(value, target)
            if folded_value:
                _promote_stage(lemmas, folded_value, stage)
                if due:
                    due_lemmas.add(folded_value)
            for folded_piece in extra_lemmas:
                _promote_stage(lemmas, folded_piece, stage)
                if due:
                    due_lemmas.add(folded_piece)
            for candidate in word_stems:
                _promote_stage(stems, candidate, stage)
                if due:
                    due_stems.add(candidate)

    return (
        {
            "lemmas": lemmas,
            "stems": stems,
            "due_lemmas": sorted(due_lemmas),
            "due_stems": sorted(due_stems),
        },
        next_due_at,
    )


def known_stage_map(
    deck: Iterable[dict[str, Any]],
    pair: LanguagePair | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Map deck forms and stems to SRS mastery stage, plus separate due sets.

    Mastery stages keep strict precedence ``mature > young > learning > new``.
    Due status is returned separately so gloss fading and review cues never
    conflate mastery with scheduling.
    """
    stage_map, _ = known_stage_map_with_next_due(deck, pair=pair, now=now)
    return stage_map


def _article_vocab_profile(
    article: Article, resolved: LanguagePair
) -> tuple[Counter[str], tuple[tuple[str, str, int], ...], int]:
    """Cached content-word counts and precomputed target stems per (article, pair)."""
    cache: dict[str, tuple[Counter[str], tuple[tuple[str, str, int], ...], int]] | None = getattr(
        article, "_vocab_profile_cache", None
    )
    if cache is None:
        cache = {}
        article._vocab_profile_cache = cache
    hit = cache.get(resolved.id)
    if hit is not None:
        return hit

    target = resolved.target
    target_code = getattr(article, "target_lang", target.code)
    counts: Counter[str] = Counter()
    for block in article.blocks:
        if block.kind not in ("p", "h"):
            continue
        at_sentence_start = True
        for span in block.spans:
            if span.lang != target_code:
                stripped = span.text.rstrip()
                if stripped:
                    at_sentence_start = bool(resolved.base.sentence_end_re.search(stripped))
                continue
            prev_end = 0
            for match in target.word_matches(span.text):
                gap = span.text[prev_end:match.start()]
                if gap and target.sentence_end_re.search(gap):
                    at_sentence_start = True
                word = match.group(0)
                prev_end = match.end()
                if target.is_proper_noun(word, at_sentence_start=at_sentence_start):
                    at_sentence_start = False
                    continue
                at_sentence_start = False
                folded = target.fold(word)
                if len(folded) < target.min_word_length or folded in target.folded_function_words:
                    continue
                counts[folded] += 1
            tail = span.text[prev_end:].rstrip()
            if tail:
                at_sentence_start = bool(target.sentence_end_re.search(tail))

    # Store sorted by frequency descending so unknown[:14] requires no sort.
    stemmed = tuple(
        (word, target.stem(word), count) for word, count in counts.most_common()
    )
    total = sum(counts.values())
    profile = (counts, stemmed, total)
    cache[resolved.id] = profile
    return profile


def article_vocabulary(article: Article, *, pair: LanguagePair | None = None) -> Counter[str]:
    """Content words in the article's target language, with their frequencies."""
    resolved = pair or get_pair_or_default(getattr(article, "language_pair", None))
    counts, _, _ = _article_vocab_profile(article, resolved)
    return Counter(counts)


def text_coverage(
    article: Article,
    deck: Iterable[dict],
    *,
    pair: LanguagePair | None = None,
    known: set[str] | None = None,
) -> dict:
    """What share of the article's target-language content words the deck covers."""
    resolved = pair or get_pair_or_default(getattr(article, "language_pair", None))
    vocabulary, stemmed, total = _article_vocab_profile(article, resolved)
    if not vocabulary:
        return {"token_ratio": 1.0, "type_ratio": 1.0, "tokens": 0, "types": 0,
                "known_types": 0, "unknown": []}

    stems = known if known is not None else known_stems(deck, pair=resolved)
    if not stems:
        return {
            "token_ratio": 0.0, "type_ratio": 0.0,
            "tokens": total, "types": len(vocabulary),
            "known_types": 0,
            "unknown": [word for word, _, _ in stemmed[:12]],
        }

    known_tokens = 0
    known_types = 0
    unknown: list[str] = []
    for word, word_stem, count in stemmed:
        if word_stem in stems:
            known_tokens += count
            known_types += 1
        elif len(unknown) < 14:
            unknown.append(word)

    return {
        "token_ratio": round(known_tokens / total, 3),
        "type_ratio": round(known_types / len(vocabulary), 3),
        "tokens": total,
        "types": len(vocabulary),
        "known_types": known_types,
        "unknown": unknown,
    }


def verdict(token_ratio: float, *, pair: LanguagePair | None = None) -> tuple[str, str]:
    """A plain-language reading of the coverage number."""
    resolved = pair or DEFAULT_PAIR
    t_name = resolved.target.name
    b_name = resolved.base.name
    if token_ratio >= 0.97:
        return "comfortable", f"You know almost every {t_name} word here. Read it for fluency."
    if token_ratio >= 0.90:
        return "stretch", "A few new words per paragraph. This is the range where reading teaches most."
    if token_ratio >= 0.75:
        return "demanding", "Dense with new words. Expect to look things up."
    return "immersion", f"Most of this {t_name} is new. Lean on the {b_name} and enjoy the shape of it."
