"""DOM Readability candidate scoring, <br> prose fallback, and article extraction."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..languages import LanguagePair
from .blocks import _CITATION_RE as _CITATION_RE
from .blocks import _DOI_RE as _DOI_RE
from .blocks import _FULLNAME_CITE_RE as _FULLNAME_CITE_RE
from .blocks import _JOURNAL_RE as _JOURNAL_RE
from .blocks import _QUOTED_TITLE_RE as _QUOTED_TITLE_RE
from .blocks import _YEAR_PAREN_RE as _YEAR_PAREN_RE
from .blocks import _looks_like_citation as _looks_like_citation
from .blocks import _looks_like_headline as _looks_like_headline
from .blocks import blocks_from_text as blocks_from_text
from .blocks import normalize_blocks as normalize_blocks
from .blocks import split_paragraphs as split_paragraphs
from .dom import (
    _BLOCK_OR_CONTAINER_TAGS,
    _BREAK_TAGS,
    _clean_text,
    _compute_dom_metrics,
    _count_source_units,
    _link_density,
    _Node,
    _TreeBuilder,
    _walk_blocks,
)
from .http import MIN_SOURCE_WORDS, FetchError
from .jsonld import _ARTICLE_JSONLD_TYPES as _ARTICLE_JSONLD_TYPES
from .jsonld import _extract_jsonld_fallback as _extract_jsonld_fallback
from .jsonld import _iter_jsonld_objects as _iter_jsonld_objects
from .jsonld import _jsonld_accessible_flag as _jsonld_accessible_flag
from .jsonld import _jsonld_author as _jsonld_author
from .jsonld import _jsonld_types as _jsonld_types
from .jsonld import _jsonld_url as _jsonld_url
from .jsonld import _parse_json_ld as _parse_json_ld
from .jsonld import _rank_jsonld_object as _rank_jsonld_object
from .lang_detect import resolve_declared_lang
from .metadata import _BYLINE_RE as _BYLINE_RE
from .metadata import _DATE_WORDS as _DATE_WORDS
from .metadata import _diagnose_short_html as _diagnose_short_html
from .metadata import _find_byline as _find_byline
from .metadata import _find_canonical as _find_canonical
from .metadata import _find_lang as _find_lang
from .metadata import _page_title as _page_title

_POSITIVE = {"article": 40, "main": 25, "section": 5}
_POSITIVE_HINT = re.compile(
    r"(?:^|[\s_-])(?:article|post|content|entry|story|prose|body|markdown|text|blog)(?:$|[\s_-])",
    re.I,
)
_NEGATIVE_HINT = re.compile(
    r"(?:^|[\s_-])(?:comments?|comment-list|share|share-bar|related|sidebar|promo|newsletter|"
    r"subscribe|footer|site-header|page-header|nav|navbar|navigation|menu|social|advert|"
    r"ads?|breadcrumb|breadcrumbs|byline|tags|cookie|cookies|banner)(?:$|[\s_-])",
    re.I,
)
_CANDIDATE_TAGS = {"article", "main", "section", "div", "td", "form"}


def _extract_br_segments(node: _Node) -> list[str]:
    segments: list[str] = []
    buf: list[str] = []
    br_run = 0

    def flush() -> None:
        text = _clean_text("".join(buf))
        buf.clear()
        if text:
            segments.append(text)

    for item in node.content:
        if isinstance(item, _Node):
            if item.tag == "br":
                br_run += 1
                if br_run >= 2:
                    flush()
                else:
                    buf.append(" ")
            elif item.tag in _BREAK_TAGS:
                br_run = 0
                flush()
            else:
                text_piece = item._raw_text()
                if text_piece.strip():
                    br_run = 0
                if text_piece:
                    buf.append(text_piece)
        else:
            if item.strip():
                br_run = 0
            buf.append(item)
    flush()
    return segments


def _direct_br_count(node: _Node) -> int:
    if node._metrics is not None:
        return node._metrics.direct_br_count
    return sum(1 for item in node.content if isinstance(item, _Node) and item.tag == "br")


def _has_block_or_container_desc(node: _Node) -> bool:
    if node._metrics is not None:
        return node._metrics.has_block_or_container_desc
    return any(True for _ in node.find_all(_BLOCK_OR_CONTAINER_TAGS))


def _extract_leaf_div_prose(div: _Node, *, pair: LanguagePair | None) -> list[str]:
    if _has_block_or_container_desc(div) or _link_density(div) > 0.55:
        return []
    if _direct_br_count(div) >= 2:
        return [seg for seg in _extract_br_segments(div) if _count_source_units(seg, pair=pair) >= 5]
    text = _clean_text(div.all_text())
    return [text] if _count_source_units(text, pair=pair) >= 5 else []


def _extract_div_br_prose(node: _Node, *, pair: LanguagePair | None = None) -> list[str]:
    out: list[str] = []
    if _direct_br_count(node) >= 2:
        out.extend(seg for seg in _extract_br_segments(node) if _count_source_units(seg, pair=pair) >= 5)
    for div in node.find_all({"div"}):
        out.extend(_extract_leaf_div_prose(div, pair=pair))
    return out


def _score_candidate_node(node: _Node, units: int) -> float:
    """Compute the Readability score for a candidate container node."""
    metrics = node._metrics
    assert metrics is not None
    score = (float(units * 5) + _POSITIVE.get(node.tag, 0)) * (1.0 - _link_density(node))
    hint = node.classes
    if _POSITIVE_HINT.search(hint):
        score *= 1.35
    if _NEGATIVE_HINT.search(hint):
        score *= 0.25
    return score - metrics.child_count * 2


def _select_best_candidate(
    root: _Node, preorder: list[_Node], stats_fn: Callable[[_Node], tuple[int, int]]
) -> _Node | None:
    """Rank eligible candidate containers using ``stats_fn(node) -> (segment_count, units)``."""
    best_node: _Node | None = None
    best_score = float("-inf")
    for node in preorder:
        if node is not root and node.tag not in _CANDIDATE_TAGS:
            continue
        count, units = stats_fn(node)
        if count < 2:
            continue
        score = _score_candidate_node(node, units)
        if score > best_score:
            best_score, best_node = score, node
    return best_node


def _count_br_qual_segments(node: _Node, *, pair: LanguagePair | None) -> tuple[int, int]:
    count = 0
    units_total = 0
    for seg in _extract_br_segments(node):
        units = _count_source_units(seg, pair=pair)
        if units >= 8:
            count += 1
            units_total += units
    return count, units_total


def _leaf_div_qual_stats(item: _Node, *, pair: LanguagePair | None) -> tuple[int, int]:
    cm = item._metrics
    assert cm is not None
    if item.tag != "div" or cm.has_block_or_container_desc or _link_density(item) > 0.55:
        return 0, 0
    if cm.direct_br_count >= 2:
        return _count_br_qual_segments(item, pair=pair)
    if cm.trimmed_len > 0:
        units = _count_source_units(_clean_text(item.all_text()), pair=pair)
        if units >= 8:
            return 1, units
    return 0, 0


def _compute_br_leaf_stats(
    preorder: list[_Node], *, pair: LanguagePair | None
) -> tuple[dict[int, int], dict[int, int]]:
    desc_leaf_counts: dict[int, int] = {}
    desc_leaf_units: dict[int, int] = {}
    for node in reversed(preorder):
        c_count = 0
        c_units = 0
        for item in node.content:
            if not isinstance(item, _Node):
                continue
            cid = id(item)
            leaf_count, leaf_units = _leaf_div_qual_stats(item, pair=pair)
            c_count += desc_leaf_counts.get(cid, 0) + leaf_count
            c_units += desc_leaf_units.get(cid, 0) + leaf_units
        if c_count:
            nid = id(node)
            desc_leaf_counts[nid] = c_count
            desc_leaf_units[nid] = c_units
    return desc_leaf_counts, desc_leaf_units


def _collect_candidate_raw_blocks(best: _Node, *, pair: LanguagePair | None) -> list[dict[str, str]]:
    raw_blocks: list[dict[str, str]] = []
    for node in _walk_blocks(best, inside_main=(best.tag in {"article", "main"})):
        text = _clean_text(node.all_text())
        if not text or _link_density(node) > 0.55:
            continue
        kind = "h" if node.tag in {"h1", "h2", "h3", "h4"} else "p"
        if (kind == "p" and _count_source_units(text, pair=pair) < 5) or (kind == "h" and len(text) < 2):
            continue
        raw_blocks.append({"kind": kind, "text": text})
    return raw_blocks


def _augment_with_div_br_prose(
    best: _Node, raw_blocks: list[dict[str, str]], norm: dict[str, Any],
    *, title: str | None, byline: str | None, min_words: int, pair: LanguagePair | None,
) -> dict[str, Any]:
    existing_p = {b["text"] for b in raw_blocks if b["kind"] == "p"}
    extra_segs = [seg for seg in _extract_div_br_prose(best, pair=pair) if seg not in existing_p]
    if not extra_segs:
        return norm
    combined = [*raw_blocks, *({"kind": "p", "text": seg} for seg in extra_segs)]
    combined_norm = normalize_blocks(
        combined, title=title, byline=byline, min_words=min_words, pair=pair, drop_citations=True, dedupe=True
    )
    return combined_norm if combined_norm["words"] > norm["words"] else norm


def _extract_candidate_blocks(
    best: _Node, *, title: str | None, byline: str | None, min_words: int, pair: LanguagePair | None
) -> dict[str, Any]:
    raw_blocks = _collect_candidate_raw_blocks(best, pair=pair)
    norm = normalize_blocks(
        raw_blocks, title=title, byline=byline, min_words=min_words, pair=pair, drop_citations=True, dedupe=True
    )
    if norm["meets_min_words"]:
        return norm
    return _augment_with_div_br_prose(
        best, raw_blocks, norm, title=title, byline=byline, min_words=min_words, pair=pair
    )


def _paragraph_stats(node: _Node) -> tuple[int, int]:
    metrics = node._metrics
    assert metrics is not None
    return metrics.desc_qual_p_count, metrics.desc_qual_p_units


def _extract_br_fallback(
    root: _Node, preorder: list[_Node],
    *, title: str | None, byline: str | None, min_words: int, pair: LanguagePair | None,
) -> dict[str, Any] | None:
    desc_leaf_counts, desc_leaf_units = _compute_br_leaf_stats(preorder, pair=pair)

    def _br_stats(node: _Node) -> tuple[int, int]:
        metrics = node._metrics
        assert metrics is not None
        nid = id(node)
        seg_count, seg_units = desc_leaf_counts.get(nid, 0), desc_leaf_units.get(nid, 0)
        if metrics.direct_br_count >= 2:
            br_c, br_u = _count_br_qual_segments(node, pair=pair)
            seg_count += br_c
            seg_units += br_u
        return seg_count, seg_units

    best_br = _select_best_candidate(root, preorder, _br_stats)
    if best_br is None:
        return None
    return _extract_candidate_blocks(best_br, title=title, byline=byline, min_words=min_words, pair=pair)


def _parse_html_document(html_text: str) -> _TreeBuilder:
    builder = _TreeBuilder()
    try:
        builder.feed(html_text)
        builder.close()
    except Exception as exc:
        raise FetchError(f"could not parse the page: {exc}", code="parse_error") from None
    return builder


def _extract_best_normalized_blocks(
    root: _Node, preorder: list[_Node], json_ld: dict[str, Any],
    *, title: str | None, byline: str | None, min_words: int, pair: LanguagePair | None,
) -> tuple[dict[str, Any] | None, list[str]]:
    warnings: list[str] = []
    normalized: dict[str, Any] | None = None
    best = _select_best_candidate(root, preorder, _paragraph_stats)
    if best is not None:
        normalized = _extract_candidate_blocks(best, title=title, byline=byline, min_words=min_words, pair=pair)

    if normalized is None or not normalized["meets_min_words"]:
        br_norm = _extract_br_fallback(root, preorder, title=title, byline=byline, min_words=min_words, pair=pair)
        if br_norm is not None and (normalized is None or br_norm["words"] > normalized["words"]):
            normalized = br_norm

    if normalized is None or not normalized["meets_min_words"]:
        ld_norm = _extract_jsonld_fallback(json_ld, title=title, byline=byline, min_words=min_words, pair=pair)
        if ld_norm is not None:
            normalized = ld_norm
            warnings.append("extracted body text from structured JSON-LD metadata")

    return normalized, warnings


def extract_article(
    html_text: str, *, pair: LanguagePair | None = None, min_words: int = MIN_SOURCE_WORDS
) -> dict[str, Any]:
    """Pull the title, byline, metadata, and body paragraphs out of a page."""
    builder = _parse_html_document(html_text)
    root = builder.root
    preorder = _compute_dom_metrics(root, pair=pair)
    json_ld = _parse_json_ld(builder.json_ld_blocks)

    title = _page_title(root, builder.title_text) or json_ld.get("headline")
    byline = _find_byline(root) or json_ld.get("author")
    canonical_url = _find_canonical(root) or json_ld.get("url")
    declared_lang = _find_lang(root, builder.json_ld_blocks)

    normalized, warnings = _extract_best_normalized_blocks(
        root, preorder, json_ld, title=title, byline=byline, min_words=min_words, pair=pair
    )
    if normalized is None or not normalized["meets_min_words"]:
        words = 0 if normalized is None else normalized["words"]
        raise _diagnose_short_html(html_text, words=words, json_ld=json_ld, builder=builder)

    lang = resolve_declared_lang(declared_lang, normalized["blocks"], title=normalized["title"])

    return {
        "title": normalized["title"],
        "byline": normalized["byline"],
        "blocks": normalized["blocks"],
        "words": normalized["words"],
        "dropped_citations": normalized["dropped_citations"],
        "canonical_url": canonical_url,
        "lang": lang,
        "warnings": warnings,
    }
