"""JSON-LD structured metadata parsing and articleBody fallback extraction."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from ..languages import LanguagePair
from .blocks import normalize_blocks, split_paragraphs
from .dom import _clean_text
from .http import _sanitize_http_url

_ARTICLE_JSONLD_TYPES = {
    "article",
    "newsarticle",
    "blogposting",
    "reportagenewsarticle",
    "analysisnewsarticle",
    "opinionnewsarticle",
    "scholarlyarticle",
}


def _jsonld_types(obj: dict[str, Any]) -> set[str]:
    raw = obj.get("@type")
    if isinstance(raw, str):
        return {raw.strip().lower()}
    if isinstance(raw, list):
        return {str(item).strip().lower() for item in raw if isinstance(item, str)}
    return set()


def _jsonld_author(raw: Any) -> str | None:
    if isinstance(raw, str):
        cleaned = _clean_text(raw)
        return cleaned or None
    if isinstance(raw, dict):
        name = raw.get("name")
        if isinstance(name, str) and name.strip():
            return _clean_text(name)
        return None
    if isinstance(raw, list):
        names: list[str] = []
        for entry in raw:
            val = _jsonld_author(entry)
            if val and val not in names:
                names.append(val)
        return ", ".join(names) if names else None
    return None


def _jsonld_url(obj: dict[str, Any]) -> str | None:
    for key in ("url", "mainEntityOfPage"):
        val = obj.get(key)
        if isinstance(val, str):
            safe = _sanitize_http_url(val)
            if safe:
                return safe
        elif isinstance(val, dict):
            for nested_key in ("@id", "url"):
                nested = val.get(nested_key)
                if isinstance(nested, str):
                    safe = _sanitize_http_url(nested)
                    if safe:
                        return safe
    return None


def _jsonld_accessible_flag(obj: dict[str, Any]) -> bool | None:
    val = obj.get("isAccessibleForFree")
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("false", "0", "no"):
            return False
        if low in ("true", "1", "yes"):
            return True
    return None


def _iter_jsonld_objects(node: Any) -> Iterable[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        graph = node.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _iter_jsonld_objects(item)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_jsonld_objects(item)


def _jsonld_base_rank(types: set[str], *, has_body: bool, has_headline: bool) -> int:
    if types & _ARTICLE_JSONLD_TYPES:
        return 2
    if "webpage" in types or has_body or has_headline:
        return 1
    return 0


def _rank_jsonld_object(obj: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
    body = obj.get("articleBody")
    has_body = isinstance(body, str) and bool(body.strip())
    raw_headline = obj.get("headline")
    has_headline = isinstance(raw_headline, str) and bool(raw_headline.strip())
    rank = _jsonld_base_rank(_jsonld_types(obj), has_body=has_body, has_headline=has_headline)
    if rank == 0:
        return 0, None
    if has_body:
        rank += 1
    headline = raw_headline or obj.get("name")
    record = {
        "headline": _clean_text(headline) if isinstance(headline, str) and headline.strip() else None,
        "author": _jsonld_author(obj.get("author")),
        "url": _jsonld_url(obj),
        "article_body": body.strip() if isinstance(body, str) and has_body else None,
    }
    return rank, record


def _parse_json_ld(blocks: list[str]) -> dict[str, Any]:
    best: dict[str, Any] = {}
    best_rank = -1
    accessible: bool | None = None

    for raw in blocks:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for obj in _iter_jsonld_objects(parsed):
            acc = _jsonld_accessible_flag(obj)
            if acc is False:
                accessible = False
            elif acc is True and accessible is None:
                accessible = True

            rank, record = _rank_jsonld_object(obj)
            if record is not None and rank > best_rank:
                best_rank = rank
                best = record

    best["is_accessible_for_free"] = accessible
    return best


def _extract_jsonld_fallback(
    json_ld: dict[str, Any],
    *,
    title: str | None,
    byline: str | None,
    min_words: int,
    pair: LanguagePair | None,
) -> dict[str, Any] | None:
    article_body = json_ld.get("article_body")
    if not article_body:
        return None
    ld_chunks = split_paragraphs(article_body)
    ld_blocks = [{"kind": "p", "text": _clean_text(" ".join(c.splitlines()))} for c in ld_chunks]
    ld_norm = normalize_blocks(
        ld_blocks,
        title=title or json_ld.get("headline"),
        byline=byline or json_ld.get("author"),
        min_words=min_words,
        pair=pair,
        drop_citations=True,
        dedupe=True,
    )
    return ld_norm if ld_norm["meets_min_words"] else None
