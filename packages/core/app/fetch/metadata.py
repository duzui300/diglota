"""HTML metadata extraction and short-HTML failure diagnostics."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from .dom import _clean_text, _Node, _TreeBuilder
from .http import (
    _BOT_BODY_MARKERS,
    _PAYWALL_MARKERS,
    _SPA_ROOT_RE,
    FetchError,
    _sanitize_http_url,
)

_BYLINE_RE = re.compile(r"^\s*(?:by|por|written by)\s+([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+){0,3})", re.I)

_DATE_WORDS = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)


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


_LANG_TAG_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_PLACEHOLDER_LANGS = frozenset({"und", "zxx", "mul", "auto", "none", "unknown"})


def _normalize_meta_lang(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    first = raw.split(",")[0].split(";")[0].strip().replace("_", "-")
    if not first or not _LANG_TAG_RE.match(first):
        return None
    if first.split("-")[0].lower() in _PLACEHOLDER_LANGS:
        return None
    return first


def _find_meta_lang(root: _Node) -> str | None:
    http_equiv_lang: str | None = None
    for meta in root.find_all({"meta"}):
        prop = meta.attrs.get("property", "").strip().lower()
        name = meta.attrs.get("name", "").strip().lower()
        if prop == "og:locale" or name == "og:locale":
            normalized = _normalize_meta_lang(meta.attrs.get("content"))
            if normalized:
                return normalized
        if http_equiv_lang is None and meta.attrs.get("http-equiv", "").strip().lower() == "content-language":
            http_equiv_lang = _normalize_meta_lang(meta.attrs.get("content"))
    return http_equiv_lang


def _extract_jsonld_lang_value(raw: Any) -> str | None:
    if isinstance(raw, str):
        return _normalize_meta_lang(raw)
    if isinstance(raw, dict):
        for key in ("alternateName", "name", "@id"):
            val = _normalize_meta_lang(raw.get(key))
            if val:
                return val
        return None
    if isinstance(raw, list):
        for item in raw:
            val = _extract_jsonld_lang_value(item)
            if val:
                return val
    return None


def _iter_jsonld_dicts(node: Any) -> Iterable[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        graph = node.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _iter_jsonld_dicts(item)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_jsonld_dicts(item)


def _find_jsonld_lang(json_ld_blocks: list[str] | None) -> str | None:
    if not json_ld_blocks:
        return None
    for raw in json_ld_blocks:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for obj in _iter_jsonld_dicts(parsed):
            lang = _extract_jsonld_lang_value(obj.get("inLanguage"))
            if lang:
                return lang
    return None


def _find_lang(root: _Node, json_ld_blocks: list[str] | None = None) -> str | None:
    for node in root.find_all({"html"}):
        raw_lang = (node.attrs.get("lang") or node.attrs.get("xml:lang") or "").strip()
        if raw_lang:
            normalized = _normalize_meta_lang(raw_lang)
            if normalized:
                return normalized
    return _find_meta_lang(root) or _find_jsonld_lang(json_ld_blocks)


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


def _find_meta_byline(root: _Node) -> str | None:
    for node in root.find_all({"meta"}):
        name = node.attrs.get("name", "").strip().lower()
        prop = node.attrs.get("property", "").strip().lower()
        if name in ("author", "article:author", "dc.creator") or prop in ("article:author", "author"):
            content = node.attrs.get("content")
            if content:
                cleaned = _clean_text(content)
                if cleaned:
                    return cleaned
    return None


def _find_inline_byline(root: _Node) -> str | None:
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


def _find_byline(root: _Node) -> str | None:
    return _find_meta_byline(root) or _find_inline_byline(root)
