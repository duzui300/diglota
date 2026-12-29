"""Article-scoped glossary, offline lexicon, base-ruby, and IPA assembly."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from ...glossary import SURFACE_AID_FIELDS, is_exact_surface
from ...languages import (
    arabic_has_tashkeel,
    arabic_transliterate,
    deterministic_ipa,
    deterministic_pronunciation_note,
    get_pair,
    get_pair_or_default,
    has_deterministic_ipa,
    korean_reading_aid,
)
from ...lexicon import LexiconManager
from ...library import Library


def _iter_target_tokens(article: Any, *, target: Any, target_code: str) -> Iterator[str]:
    for block in article.blocks:
        for span in block.spans:
            if span.lang == target_code:
                yield from target.tokenize(span.text)


def _collect_uncovered_article_tokens(
    article: Any,
    *,
    target: Any,
    target_code: str,
    exclude_keys: set[str] | frozenset[str] | None = None,
    apply_min_length: bool = True,
) -> tuple[list[str], dict[str, str]]:
    tokens: list[str] = []
    folded_to_token: dict[str, str] = {}
    min_len = target.min_word_length if apply_min_length else 1
    for token in _iter_target_tokens(article, target=target, target_code=target_code):
        folded = target.fold(token)
        if not folded or len(folded) < min_len or folded in folded_to_token:
            continue
        if exclude_keys and f"w:{folded}" in exclude_keys:
            continue
        folded_to_token[folded] = token
        tokens.append(token)
    return tokens, folded_to_token


def _apply_arabic_surface_aids(payload: dict[str, Any], surface_term: str) -> None:
    """Populate missing Arabic pronunciation note and vocalized transliteration on ``payload``."""
    raw_note = payload.get("pronunciation_note")
    if not (isinstance(raw_note, str) and raw_note.strip()):
        note = deterministic_pronunciation_note(surface_term, "ar")
        if note:
            payload["pronunciation_note"] = note
    raw_reading = payload.get("reading")
    if not (isinstance(raw_reading, str) and raw_reading.strip()) and arabic_has_tashkeel(surface_term):
        translit = arabic_transliterate(surface_term)
        if translit:
            payload["reading"] = translit


def _apply_korean_surface_aids(payload: dict[str, Any], surface_term: str) -> None:
    """Populate missing Korean Revised Romanization reading on ``payload``."""
    raw_reading = payload.get("reading")
    if not (isinstance(raw_reading, str) and raw_reading.strip()):
        romanized = korean_reading_aid(surface_term)
        if romanized:
            payload["reading"] = romanized


def _apply_target_surface_aids(payload: dict[str, Any], surface_term: str, target_code: str) -> None:
    if not surface_term:
        return
    if target_code == "ar":
        _apply_arabic_surface_aids(payload, surface_term)
    elif target_code == "ko":
        _apply_korean_surface_aids(payload, surface_term)


def _fill_korean_reading_entries(
    out: dict[str, list[dict[str, Any]]],
    folded_to_token: Mapping[str, str],
) -> None:
    """Synthesize deterministic Korean romanization entries for Hangul tokens absent from ``out``."""
    for folded, token in folded_to_token.items():
        key = f"w:{folded}"
        if key in out:
            continue
        romanized = korean_reading_aid(token)
        if romanized:
            out[key] = [{"term": token, "gloss": "", "source": "phonetics", "reading": romanized}]


def _format_single_lexicon_hit(
    key: str,
    entry: Any,
    folded_to_token: Mapping[str, str],
    *,
    target_code: str,
    include_ipa: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = entry.to_dict()
    surface = folded_to_token.get(key[2:]) if key.startswith("w:") else None
    exact = is_exact_surface(surface, entry.term) if surface else True
    if not exact:
        for field_name in SURFACE_AID_FIELDS:
            payload.pop(field_name, None)
    surface_term = surface or entry.term
    if include_ipa and not payload.get("ipa"):
        det = deterministic_ipa(surface_term, target_code)
        if det:
            payload["ipa"] = det
    _apply_target_surface_aids(payload, surface_term, target_code)
    return payload


def _format_lexicon_hits(
    hits: Mapping[str, Any],
    folded_to_token: Mapping[str, str],
    *,
    target_code: str,
    include_ipa: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    return {
        key: [
            _format_single_lexicon_hit(
                key,
                entry,
                folded_to_token,
                target_code=target_code,
                include_ipa=include_ipa,
            )
        ]
        for key, entry in hits.items()
    }


def _has_active_base_ruby_aid(pair: Any) -> bool:
    return any(
        getattr(aid, "kind", None) == "ruby" and getattr(aid, "applies_to", None) in ("base", "both")
        for aid in getattr(pair.base, "reading_aids", ())
    )


def article_lexicon_entries(
    library: Library,
    lexicons: LexiconManager,
    active_pair_id: str,
    slug: str,
    *,
    exclude_keys: set[str] | frozenset[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Resolve uncovered target-language words in ``slug`` via the offline SQLite lexicon."""
    lib_entry = library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    pair = get_pair_or_default(getattr(article, "language_pair", active_pair_id))
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)

    tokens, folded_to_token = _collect_uncovered_article_tokens(
        article,
        target=target,
        target_code=target_code,
        exclude_keys=exclude_keys,
    )
    hits = lexicons.lookup_many(tokens, pair=pair) if tokens else {}
    out = _format_lexicon_hits(hits, folded_to_token, target_code=target.code, include_ipa=True)
    if target.code == "ko":
        _all_ko_tokens, all_ko_folded = _collect_uncovered_article_tokens(
            article,
            target=target,
            target_code=target_code,
            exclude_keys=exclude_keys,
            apply_min_length=False,
        )
        _fill_korean_reading_entries(out, all_ko_folded)
    return out


def article_base_lexicon_entries(
    library: Library,
    lexicons: LexiconManager,
    active_pair_id: str,
    slug: str,
) -> dict[str, list[dict[str, Any]]]:
    """Resolve base-language tokens in ``slug`` via the reverse pair's offline SQLite lexicon."""
    lib_entry = library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    pair = get_pair_or_default(getattr(article, "language_pair", active_pair_id))
    if not _has_active_base_ruby_aid(pair):
        return {}

    base = pair.base
    base_code = getattr(article, "base_lang", base.code)
    try:
        reverse_pair = get_pair(f"{pair.target.code}-{pair.base.code}")
    except KeyError:
        reverse_pair = None

    out: dict[str, list[dict[str, Any]]] = {}
    if reverse_pair is not None:
        tokens, folded_to_token = _collect_uncovered_article_tokens(
            article,
            target=base,
            target_code=base_code,
            exclude_keys=None,
        )
        if tokens:
            hits = lexicons.lookup_many(tokens, pair=reverse_pair)
            out = _format_lexicon_hits(hits, folded_to_token, target_code=base.code, include_ipa=False)

    if base.code == "ko":
        _all_base_tokens, all_base_folded = _collect_uncovered_article_tokens(
            article,
            target=base,
            target_code=base_code,
            exclude_keys=None,
            apply_min_length=False,
        )
        _fill_korean_reading_entries(out, all_base_folded)
    return out


def _collect_article_candidate_keys(article: Any, target: Any, target_code: str) -> list[str]:
    _tokens, folded_to_token = _collect_uncovered_article_tokens(
        article,
        target=target,
        target_code=target_code,
        exclude_keys=None,
        apply_min_length=False,
    )
    candidate_keys = [f"w:{folded}" for folded in folded_to_token]
    seen = set(candidate_keys)
    for focus in article.focus_pairs():
        folded_focus = target.fold(focus.es)
        if folded_focus:
            key = f"w:{folded_focus}"
            if key not in seen:
                seen.add(key)
                candidate_keys.append(key)
    return candidate_keys


def _glossary_item_article(item: Any) -> Any:
    return item.get("article") if isinstance(item, dict) else getattr(item, "article", None)


def _format_glossary_bucket(
    bucket: list[Any],
    *,
    slug: str,
    target_code: str,
) -> list[dict[str, Any]]:
    ordered = sorted(bucket, key=lambda item: 0 if _glossary_item_article(item) == slug else 1)
    formatted: list[dict[str, Any]] = []
    for item in ordered:
        item_dict = dict(item) if isinstance(item, dict) else item.to_dict()
        _apply_target_surface_aids(item_dict, str(item_dict.get("term") or ""), target_code)
        formatted.append(item_dict)
    return formatted


def article_glossary_entries(
    library: Library,
    slug: str,
    pair: Any,
    glossary_entries: dict[str, list[Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Collect compact target-pair glossary entries for words appearing in ``slug``."""
    lib_entry = library.get(slug)
    if lib_entry is None or not glossary_entries:
        return {}
    article = lib_entry.article
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)
    candidate_keys = _collect_article_candidate_keys(article, target, target_code)

    out: dict[str, list[dict[str, Any]]] = {}
    for key in candidate_keys:
        bucket = glossary_entries.get(key)
        if bucket:
            out[key] = _format_glossary_bucket(bucket, slug=slug, target_code=target.code)
    return out


def _entry_has_ipa(entry: Any) -> bool:
    return bool(entry.get("ipa") if isinstance(entry, dict) else getattr(entry, "ipa", None))


def _has_existing_ipa(
    key: str,
    glossary_entries: Mapping[str, list[Any]],
    lex_entries: Mapping[str, list[dict[str, Any]]],
) -> bool:
    if any(_entry_has_ipa(entry) for entry in glossary_entries.get(key, ())):
        return True
    return any(entry.get("ipa") for entry in lex_entries.get(key, ()))


def article_ipa_map(
    library: Library,
    slug: str,
    pair: Any,
    glossary_entries: dict[str, list[Any]],
    lex_entries: dict[str, list[dict[str, Any]]],
) -> dict[str, str]:
    """Build deterministic IPA fallback map for all target tokens lacking IPA in glossary/lexicon."""
    lib_entry = library.get(slug)
    if lib_entry is None:
        return {}
    article = lib_entry.article
    target = pair.target
    target_code = getattr(article, "target_lang", target.code)
    if not has_deterministic_ipa(target.code):
        return {}

    _tokens, folded_to_token = _collect_uncovered_article_tokens(
        article,
        target=target,
        target_code=target_code,
        exclude_keys=None,
        apply_min_length=False,
    )
    ipa_map: dict[str, str] = {}
    for folded, token in folded_to_token.items():
        key = f"w:{folded}"
        if _has_existing_ipa(key, glossary_entries, lex_entries):
            continue
        det = deterministic_ipa(token, target.code)
        if det:
            ipa_map[key] = det
    return ipa_map


def _merge_glossary_ahead_of_lexicon(
    glossary_article: Mapping[str, list[dict[str, Any]]],
    lex_entries: Mapping[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    entries: dict[str, list[dict[str, Any]]] = dict(lex_entries)
    for key, items in glossary_article.items():
        entries[key] = [*items, *entries[key]] if key in entries else items
    return entries


def build_article_glossary_payload(
    library: Library,
    lexicons: LexiconManager,
    *,
    slug: str,
    pair: Any,
    active_pair_id: str,
    glossary_index: Any,
) -> dict[str, Any]:
    """Assemble article-scoped glossary, lexicon, base-ruby, and IPA payload."""
    compact_keys = glossary_index.compact_keys()
    lex_entries = article_lexicon_entries(
        library,
        lexicons,
        pair.id,
        slug,
        exclude_keys=compact_keys,
    )
    index_entries = getattr(glossary_index, "entries", None) or {}
    if pair.id != active_pair_id:
        glossary_article = article_glossary_entries(library, slug, pair, index_entries)
        entries = _merge_glossary_ahead_of_lexicon(glossary_article, lex_entries)
        ipa_glossary: dict[str, list[Any]] = {}
    else:
        entries = lex_entries
        ipa_glossary = index_entries

    ipa_map = article_ipa_map(library, slug, pair, ipa_glossary, entries)
    base_entries = article_base_lexicon_entries(library, lexicons, pair.id, slug)
    return {
        "slug": slug,
        "entries": entries,
        "base_entries": base_entries,
        "count": len(entries),
        "ipa": ipa_map,
    }
