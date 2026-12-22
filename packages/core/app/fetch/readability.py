"""JSON-LD parsing, Readability candidate scoring, and plain-text block extraction."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

from ..languages import LanguagePair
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
from .http import (
    _BOT_BODY_MARKERS,
    _PAYWALL_MARKERS,
    _SPA_ROOT_RE,
    MIN_SOURCE_WORDS,
    FetchError,
    _sanitize_http_url,
)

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

_ARTICLE_JSONLD_TYPES = {
    "article",
    "newsarticle",
    "blogposting",
    "reportagenewsarticle",
    "analysisnewsarticle",
    "opinionnewsarticle",
    "scholarlyarticle",
}

_BYLINE_RE = re.compile(r"^\s*(?:by|por|written by)\s+([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+){0,3})", re.I)
_CITATION_RE = re.compile(
    r"[A-Z][\w'’-]+,\s*(?:[A-Z]\.\s*){1,3}(?:et al\.?)?\s*[,(]?\s*(?:19|20)\d{2}"
)
_FULLNAME_CITE_RE = re.compile(
    r"[A-Z][\w'’-]+,\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s*(?:[;(]|\d)"
)
_QUOTED_TITLE_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\),?\s*[\"“]")
_YEAR_PAREN_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\)")
_DOI_RE = re.compile(r"\bdoi:\s*10\.\d{4,}/|\bhttps?://doi\.org/")
_JOURNAL_RE = re.compile(r"\(\d{4}\)\s*\d+\s*\(\d+\)\s*:\s*\d+")

_DATE_WORDS = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)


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


def _rank_jsonld_object(obj: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
    body = obj.get("articleBody")
    has_body = isinstance(body, str) and bool(body.strip())
    raw_headline = obj.get("headline")
    has_headline = isinstance(raw_headline, str) and bool(raw_headline.strip())
    types = _jsonld_types(obj)
    rank = 0
    if types & _ARTICLE_JSONLD_TYPES:
        rank = 2
    elif "webpage" in types or has_body or has_headline:
        rank = 1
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


def _extract_div_br_prose(node: _Node, *, pair: LanguagePair | None = None) -> list[str]:
    out: list[str] = []
    node_metrics = node._metrics
    direct_br = (
        node_metrics.direct_br_count
        if node_metrics is not None
        else sum(1 for item in node.content if isinstance(item, _Node) and item.tag == "br")
    )
    if direct_br >= 2:
        out.extend(seg for seg in _extract_br_segments(node) if _count_source_units(seg, pair=pair) >= 5)

    for div in node.find_all({"div"}):
        div_metrics = div._metrics
        if div_metrics is not None:
            if div_metrics.has_block_or_container_desc:
                continue
        elif any(True for _ in div.find_all(_BLOCK_OR_CONTAINER_TAGS)):
            continue
        if _link_density(div) > 0.55:
            continue
        div_br = (
            div_metrics.direct_br_count
            if div_metrics is not None
            else sum(1 for item in div.content if isinstance(item, _Node) and item.tag == "br")
        )
        if div_br >= 2:
            out.extend(seg for seg in _extract_br_segments(div) if _count_source_units(seg, pair=pair) >= 5)
        else:
            text = _clean_text(div.all_text())
            if _count_source_units(text, pair=pair) >= 5:
                out.append(text)
    return out


def _looks_like_citation(text: str) -> bool:
    """Detect bibliographies, reference lists, and further-reading entries."""
    if len(text) > 700:
        return False
    if _DOI_RE.search(text) or _JOURNAL_RE.search(text):
        return True
    citations = len(_CITATION_RE.findall(text)) + len(_FULLNAME_CITE_RE.findall(text))
    if citations >= 2:
        return True
    if citations == 1 and _QUOTED_TITLE_RE.search(text):
        return True
    if citations == 1 and len(_YEAR_PAREN_RE.findall(text)) >= 1 and len(text.split()) < 45:
        return True
    if re.match(r"^\s*(?:\d{1,3}\s+){3,}", text):
        return True
    return False


def normalize_blocks(
    blocks: list[dict[str, str]],
    *,
    title: str | None,
    byline: str | None,
    min_words: int = MIN_SOURCE_WORDS,
    pair: LanguagePair | None = None,
    drop_citations: bool = False,
    dedupe: bool = False,
) -> dict[str, Any]:
    """Apply shared post-extraction normalization across URL, HTML, and plain-text sources."""
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    dropped_citations = 0

    for block in blocks:
        kind = "h" if block.get("kind") == "h" else "p"
        text = _clean_text(block.get("text", ""))
        if not text:
            continue
        if dedupe and text in seen:
            continue
        if drop_citations and kind == "p" and _looks_like_citation(text):
            dropped_citations += 1
            continue
        if kind == "h" and len(text) > 120:
            kind = "p"
        seen.add(text)
        cleaned.append({"kind": kind, "text": text})

    resolved_title = title
    while cleaned and cleaned[0]["kind"] == "h":
        resolved_title = resolved_title or cleaned[0]["text"]
        cleaned.pop(0)
    while cleaned and cleaned[-1]["kind"] == "h":
        cleaned.pop()

    paragraphs = [b for b in cleaned if b["kind"] == "p"]
    words = sum(_count_source_units(b["text"], pair=pair) for b in paragraphs)

    return {
        "title": resolved_title,
        "byline": byline,
        "blocks": cleaned,
        "words": words,
        "dropped_citations": dropped_citations,
        "meets_min_words": words >= min_words,
    }


def _diagnose_short_html(
    html_text: str,
    *,
    words: int,
    json_ld: dict[str, Any],
    builder: _TreeBuilder,
) -> FetchError:
    low = (html_text or "").lower()
    if any(marker in low for marker in _BOT_BODY_MARKERS):
        return FetchError(
            "the page looks like a bot-protection challenge rather than an article -- "
            "capture it with the Diglota browser extension or paste the text",
            code="bot_challenge",
            suggest_extension=True,
        )
    if json_ld.get("is_accessible_for_free") is False or any(marker in low for marker in _PAYWALL_MARKERS):
        return FetchError(
            f"only found {words} words of article text; this page appears to be paywalled -- "
            "capture it from your browser tab with the Diglota browser extension or paste the text",
            code="paywall",
            suggest_extension=True,
        )
    if _SPA_ROOT_RE.search(html_text or "") and (builder.script_count >= 1 or words < 40):
        return FetchError(
            f"only found {words} words because this page renders its content with JavaScript -- "
            "capture the rendered page with the Diglota browser extension or paste the text",
            code="js_required",
            suggest_extension=True,
        )
    return FetchError(
        f"only found {words} words of article text on that page -- it is probably "
        "paywalled, JavaScript-rendered, or not an article; try the Diglota browser extension or paste the text",
        code="too_short",
        suggest_extension=True,
    )


def _find_canonical(root: _Node) -> str | None:
    for link in root.find_all({"link"}):
        rels = {tok.lower() for tok in link.attrs.get("rel", "").split()}
        if "canonical" in rels:
            safe = _sanitize_http_url(link.attrs.get("href"))
            if safe:
                return safe
    for meta in root.find_all({"meta"}):
        if meta.attrs.get("property", "").strip().lower() == "og:url":
            safe = _sanitize_http_url(meta.attrs.get("content"))
            if safe:
                return safe
    return None


def _find_lang(root: _Node) -> str | None:
    for node in root.find_all({"html"}):
        lang = (node.attrs.get("lang") or node.attrs.get("xml:lang") or "").strip()
        if lang:
            return lang
    return None


def _page_title(root: _Node, title_text: str | None = None) -> str | None:
    for meta in root.find_all({"meta"}):
        prop = meta.attrs.get("property", "").strip().lower()
        name = meta.attrs.get("name", "").strip().lower()
        if prop in ("og:title", "twitter:title") or name in ("twitter:title", "og:title"):
            content = meta.attrs.get("content")
            if content:
                cleaned = _clean_text(content)
                if cleaned:
                    return cleaned
    for node in root.find_all({"h1"}):
        text = _clean_text(node.all_text())
        if 8 < len(text) < 200:
            return text
    if title_text:
        cleaned = _clean_text(title_text)
        if cleaned:
            return re.split(r"\s+[|—–-]\s+", cleaned)[0].strip() or cleaned
    return None


def _find_byline(root: _Node) -> str | None:
    for node in root.find_all({"meta"}):
        name = node.attrs.get("name", "").strip().lower()
        prop = node.attrs.get("property", "").strip().lower()
        if name in ("author", "article:author", "dc.creator") or prop in ("article:author", "author"):
            content = node.attrs.get("content")
            if content:
                cleaned = _clean_text(content)
                if cleaned:
                    return cleaned
    for node in root.find_all({"p", "span", "div", "a", "address"}):
        metrics = node._metrics
        if metrics is not None and (metrics.trimmed_len == 0 or metrics.trimmed_len > 240):
            continue
        text = _clean_text(node.all_text())
        if len(text) > 120:
            continue
        match = _BYLINE_RE.match(text)
        if not match:
            continue
        words = [w for w in match.group(1).split() if w.lower().strip(".,") not in _DATE_WORDS]
        if words:
            return " ".join(words)
    return None


def _score_candidate_node(node: _Node, units: int) -> float:
    """Compute the Readability score for a candidate container node."""
    metrics = node._metrics
    assert metrics is not None
    score = float(units * 5)
    score += _POSITIVE.get(node.tag, 0)
    score *= 1.0 - _link_density(node)
    hint = node.classes
    if _POSITIVE_HINT.search(hint):
        score *= 1.35
    if _NEGATIVE_HINT.search(hint):
        score *= 0.25
    score -= metrics.child_count * 2
    return score


def _select_best_candidate(
    root: _Node,
    preorder: list[_Node],
    stats_fn: Callable[[_Node], tuple[int, int]],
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
            best_score = score
            best_node = node
    return best_node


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
            c_count += desc_leaf_counts.get(cid, 0)
            c_units += desc_leaf_units.get(cid, 0)
            cm = item._metrics
            assert cm is not None
            if item.tag == "div" and not cm.has_block_or_container_desc and _link_density(item) <= 0.55:
                if cm.direct_br_count >= 2:
                    for seg in _extract_br_segments(item):
                        units = _count_source_units(seg, pair=pair)
                        if units >= 8:
                            c_count += 1
                            c_units += units
                elif cm.trimmed_len > 0:
                    units = _count_source_units(_clean_text(item.all_text()), pair=pair)
                    if units >= 8:
                        c_count += 1
                        c_units += units
        if c_count:
            nid = id(node)
            desc_leaf_counts[nid] = c_count
            desc_leaf_units[nid] = c_units
    return desc_leaf_counts, desc_leaf_units


def _extract_candidate_blocks(
    best: _Node,
    *,
    title: str | None,
    byline: str | None,
    min_words: int,
    pair: LanguagePair | None,
) -> dict[str, Any]:
    raw_blocks: list[dict[str, str]] = []
    for node in _walk_blocks(best, inside_main=(best.tag in {"article", "main"})):
        text = _clean_text(node.all_text())
        if not text or _link_density(node) > 0.55:
            continue
        kind = "h" if node.tag in {"h1", "h2", "h3", "h4"} else "p"
        if kind == "p" and _count_source_units(text, pair=pair) < 5:
            continue
        if kind == "h" and len(text) < 2:
            continue
        raw_blocks.append({"kind": kind, "text": text})

    norm = normalize_blocks(
        raw_blocks, title=title, byline=byline, min_words=min_words,
        pair=pair, drop_citations=True, dedupe=True,
    )
    if not norm["meets_min_words"]:
        existing_p = {b["text"] for b in raw_blocks if b["kind"] == "p"}
        extra_segs = [
            seg for seg in _extract_div_br_prose(best, pair=pair)
            if seg not in existing_p
        ]
        if extra_segs:
            combined = [*raw_blocks, *({"kind": "p", "text": seg} for seg in extra_segs)]
            combined_norm = normalize_blocks(
                combined, title=title, byline=byline, min_words=min_words,
                pair=pair, drop_citations=True, dedupe=True,
            )
            if combined_norm["words"] > norm["words"]:
                norm = combined_norm
    return norm


def _paragraph_stats(node: _Node) -> tuple[int, int]:
    metrics = node._metrics
    assert metrics is not None
    return metrics.desc_qual_p_count, metrics.desc_qual_p_units


def _extract_br_fallback(
    root: _Node,
    preorder: list[_Node],
    *,
    title: str | None,
    byline: str | None,
    min_words: int,
    pair: LanguagePair | None,
) -> dict[str, Any] | None:
    desc_leaf_counts, desc_leaf_units = _compute_br_leaf_stats(preorder, pair=pair)

    def _br_stats(node: _Node) -> tuple[int, int]:
        metrics = node._metrics
        assert metrics is not None
        nid = id(node)
        seg_count = desc_leaf_counts.get(nid, 0)
        seg_units = desc_leaf_units.get(nid, 0)
        if metrics.direct_br_count >= 2:
            for seg in _extract_br_segments(node):
                units = _count_source_units(seg, pair=pair)
                if units >= 8:
                    seg_count += 1
                    seg_units += units
        return seg_count, seg_units

    best_br = _select_best_candidate(root, preorder, _br_stats)
    if best_br is None:
        return None
    return _extract_candidate_blocks(
        best_br, title=title, byline=byline, min_words=min_words, pair=pair
    )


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


def extract_article(
    html_text: str,
    *,
    pair: LanguagePair | None = None,
    min_words: int = MIN_SOURCE_WORDS,
) -> dict[str, Any]:
    """Pull the title, byline, metadata, and body paragraphs out of a page."""
    builder = _TreeBuilder()
    try:
        builder.feed(html_text)
        builder.close()
    except Exception as exc:
        raise FetchError(f"could not parse the page: {exc}", code="parse_error") from None

    root = builder.root
    preorder = _compute_dom_metrics(root, pair=pair)
    json_ld = _parse_json_ld(builder.json_ld_blocks)

    title = _page_title(root, builder.title_text) or json_ld.get("headline")
    byline = _find_byline(root) or json_ld.get("author")
    canonical_url = _find_canonical(root) or json_ld.get("url")
    lang = _find_lang(root)
    warnings: list[str] = []

    normalized: dict[str, Any] | None = None
    best = _select_best_candidate(root, preorder, _paragraph_stats)
    if best is not None:
        normalized = _extract_candidate_blocks(
            best, title=title, byline=byline, min_words=min_words, pair=pair
        )

    if normalized is None or not normalized["meets_min_words"]:
        br_norm = _extract_br_fallback(
            root, preorder, title=title, byline=byline, min_words=min_words, pair=pair
        )
        if br_norm is not None and (normalized is None or br_norm["words"] > normalized["words"]):
            normalized = br_norm

    if normalized is None or not normalized["meets_min_words"]:
        ld_norm = _extract_jsonld_fallback(
            json_ld, title=title, byline=byline, min_words=min_words, pair=pair
        )
        if ld_norm is not None:
            normalized = ld_norm
            warnings.append("extracted body text from structured JSON-LD metadata")

    if normalized is None or not normalized["meets_min_words"]:
        words = 0 if normalized is None else normalized["words"]
        raise _diagnose_short_html(html_text, words=words, json_ld=json_ld, builder=builder)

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


def split_paragraphs(text: str) -> list[str]:
    """Split plain text on blank lines, falling back to single newlines when none exist."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    chunks = [c for c in re.split(r"\n[ \t]*\n", raw) if c.strip()]
    if len(chunks) <= 1:
        lines = [line for line in raw.split("\n") if line.strip()]
        if len(lines) > 1:
            chunks = lines
    return chunks


def _looks_like_headline(line: str) -> bool:
    stripped = line.strip()
    return 3 < len(stripped) <= 120 and not stripped.endswith(
        (".", "!", "?", ":", ",", ";", "。", "！", "？")
    )


def blocks_from_text(
    text: str,
    *,
    min_words: int = MIN_SOURCE_WORDS,
    pair: LanguagePair | None = None,
    strip_headline: bool = True,
    title_hint: str | None = None,
) -> dict[str, Any]:
    """Build normalized article blocks from plain text pasted by the reader."""
    chunks = split_paragraphs(text)

    blocks: list[dict[str, str]] = []
    title: str | None = None
    byline: str | None = None
    hint_clean = (title_hint or "").strip()

    for chunk in chunks:
        lines = [line.strip() for line in chunk.split("\n") if line.strip()]
        if not lines:
            continue
        heading = re.match(r"^#{1,6}\s+(.*?)\s*#*$", lines[0])
        if heading and len(lines) == 1:
            text_ = _clean_text(heading.group(1))
            if text_:
                blocks.append({"kind": "h", "text": text_})
            continue
        joined = _clean_text(" ".join(lines))
        if byline is None and not blocks and joined.lower().startswith("by ") and len(joined) < 90:
            byline = joined[3:].strip()
            continue
        if title is None and not blocks and len(lines) == 1:
            if hint_clean:
                if joined.casefold() == hint_clean.casefold():
                    title = joined
                    continue
            elif strip_headline and _looks_like_headline(lines[0]):
                title = joined
                continue
        if joined:
            blocks.append({"kind": "p", "text": joined})

    normalized = normalize_blocks(
        blocks,
        title=title,
        byline=byline,
        min_words=min_words,
        pair=pair,
        drop_citations=False,
        dedupe=False,
    )

    if not normalized["meets_min_words"]:
        raise FetchError(
            f"only {normalized['words']} words of text, and weaving a lesson needs at least {min_words} -- "
            "a headline or a summary is not enough to build one from",
            code="too_short",
        )

    return {
        "title": normalized["title"],
        "byline": normalized["byline"],
        "blocks": normalized["blocks"],
        "words": normalized["words"],
        "dropped_citations": 0,
    }
