"""Deterministic zero-LLM offline drills and vocabulary checks built from an article."""

from __future__ import annotations

import re
from typing import Any

from .diglot import Article
from .languages import LanguagePair, get_pair_or_default

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+")
_PAREN_GLOSS_RE = re.compile(r"\s*\(\*[^*]+?\*\)")
_EDGE_PUNCT = " .,:;!?¿¡\"'()[]"


def _article_sentences(article: Article) -> list[str]:
    sentences: list[str] = []
    for block in article.blocks:
        if block.kind != "p":
            continue
        plain = _PAREN_GLOSS_RE.sub("", block.plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        if not plain:
            continue
        for sent in _SENTENCE_SPLIT_RE.split(plain):
            cleaned = sent.strip()
            if len(cleaned) >= 18:
                sentences.append(cleaned)
    return sentences


def _find_surface_match(sentence: str, term: str, *, pair: LanguagePair) -> tuple[int, int] | None:
    raw_term = term.strip()
    if not raw_term:
        return None
    prefix = r"(?<!\w)" if re.match(r"^\w", raw_term) else ""
    suffix = r"(?!\w)" if re.search(r"\w$", raw_term) else ""
    direct = re.search(f"{prefix}{re.escape(raw_term)}{suffix}", sentence, flags=re.IGNORECASE)
    if direct:
        return (direct.start(), direct.end())

    target_folded = pair.target.fold(raw_term)
    if not target_folded:
        return None

    term_tokens = [pair.target.fold(t) for t in pair.target.tokenize(raw_term) if t]
    if not term_tokens:
        return None
    matches = list(pair.target.word_re.finditer(sentence))
    n = len(term_tokens)
    for i in range(0, len(matches) - n + 1):
        window = [pair.target.fold(m.group(0)) for m in matches[i : i + n]]
        if window == term_tokens:
            return (matches[i].start(), matches[i + n - 1].end())
    return None


def _term_variants(raw_term: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"[/,;]+", raw_term or "") if p.strip()]
    seen: list[str] = []
    for part in parts:
        cleaned = re.sub(r"\s+", " ", part).strip(_EDGE_PUNCT)
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _collect_candidates(article: Article, pair: LanguagePair) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(term: str, gloss: str | None, examples: list[str] | None = None, *, priority: int = 0) -> None:
        cleaned = re.sub(r"\s+", " ", (term or "").strip()).strip(_EDGE_PUNCT)
        if not cleaned:
            return
        primary = _term_variants(cleaned)[0] if _term_variants(cleaned) else cleaned
        key = pair.target.fold(primary)
        if not key or len(key) < 2 or key in seen_keys:
            return
        if key in pair.target.folded_function_words:
            return
        seen_keys.add(key)
        candidates.append({
            "raw": cleaned,
            "primary": primary,
            "variants": _term_variants(cleaned),
            "gloss": (gloss or "").strip(),
            "examples": [e.strip() for e in (examples or []) if e and e.strip()],
            "priority": priority,
        })

    for fp in article.focus_pairs():
        _add(fp.es, fp.en, priority=3)

    for anchor in article.vocab:
        _add(anchor.term, anchor.gloss, anchor.examples, priority=2)

    for block in article.blocks:
        if block.kind != "p":
            continue
        for span in block.spans:
            if span.lang != article.target_lang:
                continue
            text = span.text.strip(" \t\r\n.,;:!?\"'()[]¿¡—–-")
            if not text:
                continue
            if span.gloss and len(text) <= 48:
                _add(text, span.gloss, priority=1)

    if not candidates:
        for block in article.blocks:
            if block.kind != "p":
                continue
            for span in block.spans:
                if span.lang != article.target_lang:
                    continue
                for word in pair.target.tokenize(span.text):
                    if len(pair.target.fold(word)) >= 4:
                        _add(word, None, priority=0)
                        if len(candidates) >= 12:
                            break
                if len(candidates) >= 12:
                    break
            if len(candidates) >= 12:
                break

    return candidates


def _sentence_and_span(
    candidate: dict[str, Any], sentences: list[str], pair: LanguagePair
) -> tuple[str | None, tuple[int, int] | None]:
    for sent in sentences:
        for variant in candidate["variants"]:
            span = _find_surface_match(sent, variant, pair=pair)
            if span:
                return sent, span
    for example in candidate["examples"]:
        cleaned = _PAREN_GLOSS_RE.sub("", example).strip()
        for variant in candidate["variants"]:
            span = _find_surface_match(cleaned, variant, pair=pair)
            if span:
                return cleaned, span
    return None, None


def build_offline_drills(article: Article, *, limit: int = 8) -> list[dict[str, Any]]:
    """Build deterministic cloze and vocabulary recall drills without calling an LLM."""
    pair = get_pair_or_default(getattr(article, "language_pair", None))
    target_name = pair.target.name
    sentences = _article_sentences(article)
    candidates = _collect_candidates(article, pair)

    drills: list[dict[str, Any]] = []
    used_sentences: set[str] = set()

    for cand in candidates:
        if len(drills) >= limit:
            break
        gloss = cand["gloss"]
        sent, span = _sentence_and_span(cand, sentences, pair)
        if sent and span:
            if sent in used_sentences and len(sentences) > len(used_sentences):
                alt_sent, alt_span = _sentence_and_span(
                    cand, [s for s in sentences if s not in used_sentences], pair
                )
                if alt_sent and alt_span:
                    sent, span = alt_sent, alt_span
            used_sentences.add(sent)
            start, end = span
            surface = sent[start:end]
            blanked = f"{sent[:start]}_____{sent[end:]}"
            hint = f"Means: {gloss}" if gloss else f"Fill in the {target_name} word from the lesson"
            drills.append({
                "kind": "cloze",
                "prompt": blanked,
                "en": blanked,
                "answer": surface,
                "target": surface,
                "es": surface,
                "gloss": gloss,
                "hint": hint,
                "focus": f"cloze: {gloss}" if gloss else "context cloze",
                "vocabulary": [gloss] if gloss else [],
            })
        elif gloss:
            answer = cand["primary"]
            prefix = answer[:2] if len(answer) > 3 else answer[:1]
            hint = f"Starts with “{prefix}…” ({len(answer)} chars)" if len(answer) > 2 else ""
            prompt = f"Write the {target_name} expression for “{gloss}”."
            drills.append({
                "kind": "vocab",
                "prompt": prompt,
                "en": prompt,
                "answer": answer,
                "target": answer,
                "es": answer,
                "gloss": gloss,
                "hint": hint,
                "focus": "vocabulary recall",
                "vocabulary": [gloss],
            })

    return drills


def build_offline_quiz(article: Article, *, limit: int = 5) -> list[dict[str, Any]]:
    """Build a deterministic offline vocabulary and context check for an article."""
    pair = get_pair_or_default(getattr(article, "language_pair", None))
    target_name = pair.target.name
    sentences = _article_sentences(article)
    candidates = _collect_candidates(article, pair)

    questions: list[dict[str, Any]] = []
    for idx, cand in enumerate(candidates):
        if len(questions) >= limit:
            break
        gloss = cand["gloss"]
        sent, span = _sentence_and_span(cand, sentences, pair)
        surface = sent[span[0] : span[1]] if sent and span else None
        term = surface or cand["primary"]

        if gloss and (idx % 2 == 0 or not sent):
            snippet = f" — “{sent}”" if sent and len(sent) <= 180 else ""
            questions.append({
                "kind": "vocab",
                "question": f"What does “{term}” mean in this lesson?{snippet}",
                "expected": gloss,
                "hint": f"Find “{term}” in the article and check the surrounding {pair.base.name} context.",
            })
        elif sent and span and surface:
            start, end = span
            blanked = f"{sent[:start]}_____{sent[end:]}"
            questions.append({
                "kind": "cloze",
                "question": f"Complete this sentence from the lesson in {target_name}: {blanked}",
                "expected": surface,
                "hint": f"Means: {gloss}" if gloss else f"Check the {target_name} phrasing in the article.",
            })
        elif gloss:
            questions.append({
                "kind": "vocab",
                "question": f"What is the {target_name} expression for “{gloss}” in this lesson?",
                "expected": term,
                "hint": f"Starts with “{term[:2]}…”" if len(term) > 2 else "Check the focus vocabulary list.",
            })

    return questions
