"""Vocabulary deck query orchestration and article-scoped offline lexicon lookup."""

from __future__ import annotations

from typing import Any

from .. import vocab
from ..languages import deterministic_ipa, get_pair_or_default
from ..lexicon import LexiconManager
from ..library import Library
from ..store import Store

_VALID_SORT_MODES = frozenset({"recent", "alpha", "due", "stuck"})


def _collect_uncovered_article_tokens(
    article: Any,
    *,
    target: Any,
    target_code: str,
    exclude_keys: set[str] | frozenset[str] | None,
) -> tuple[list[str], dict[str, str]]:
    tokens: list[str] = []
    folded_to_token: dict[str, str] = {}
    for block in article.blocks:
        for span in block.spans:
            if span.lang != target_code:
                continue
            for token in target.tokenize(span.text):
                folded = target.fold(token)
                if not folded or len(folded) < target.min_word_length or folded in folded_to_token:
                    continue
                if exclude_keys and f"w:{folded}" in exclude_keys:
                    continue
                folded_to_token[folded] = token
                tokens.append(token)
    return tokens, folded_to_token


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
    if not tokens:
        return {}

    hits = lexicons.lookup_many(tokens, pair=pair)
    out: dict[str, list[dict[str, Any]]] = {}
    for key, entry in hits.items():
        payload = entry.to_dict()
        if not payload.get("ipa"):
            surface = folded_to_token.get(key[2:]) if key.startswith("w:") else None
            det = deterministic_ipa(surface or entry.term, target.code)
            if det:
                payload["ipa"] = det
        out[key] = [payload]
    return out


def list_deck_words(
    store: Store,
    library: Library,
    *,
    pair_id: str,
    search: str | None = None,
    stage: str | None = None,
    sort: str | None = None,
    limit: int,
    offset: int = 0,
    include_preview: bool = True,
    max_limit: int,
) -> dict[str, Any]:
    """Query paginated deck words with article title enrichment and stage counts."""
    page_limit = max(1, min(int(limit), max_limit))
    page_offset = max(0, int(offset))
    stage_filter = (stage or "").strip().lower() or None
    if stage_filter == "all":
        stage_filter = None
    sort_mode = (sort or "").strip().lower()
    if sort_mode not in _VALID_SORT_MODES:
        sort_mode = "recent"

    titles = {
        entry.article.slug: entry.article.title
        for entry in library.all(pair_id=pair_id)
    }
    query = vocab.fold((search or "").strip())
    matching_slugs = (
        [slug for slug, title in titles.items() if query in vocab.fold(title)]
        if query
        else None
    )
    rows = store.list_words(
        limit=page_limit,
        offset=page_offset,
        search=query or None,
        article_slugs=matching_slugs,
        stage=stage_filter,
        sort=sort_mode,
        language_pair=pair_id,
        include_preview=False,
    )
    for row in rows:
        row["article_title"] = titles.get(row.get("article_slug") or "", "")
    if include_preview:
        store.attach_previews(rows)

    total = store.word_count(language_pair=pair_id)
    stages = store.stage_counts(
        search=query or None, article_slugs=matching_slugs, language_pair=pair_id
    )
    matched = stages.get(stage_filter, 0) if stage_filter else sum(stages.values())
    return {
        "words": rows,
        "total": total,
        "limit": page_limit,
        "offset": page_offset,
        "matched": matched,
        "stages": stages,
    }
