"""Lightweight stdlib HTML DOM tree, parser, metrics, and block walker."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from ..languages import LanguagePair

# Unconditionally non-prose elements. <header>, <footer>, and <form> are kept
# in the tree so article headers and ASP.NET full-page <form> wrappers survive.
_DROP = {
    "script", "style", "noscript", "svg", "iframe", "nav", "aside",
    "button", "select", "textarea", "template", "rt", "rp",
}
_RAW_SKIP_TAGS = {"script", "style", "noscript", "textarea", "template"}
_CONTAINER_RECOVERY_TAGS = {"article", "main"}
_RUBY_SKIP_TAGS = frozenset({"rt", "rp"})
_RUBY_SIBLING_TAGS = frozenset({"rb", "rt", "rp", "rtc"})
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "figcaption"}
_BLOCK_OR_CONTAINER_TAGS = _BLOCK_TAGS | {"div", "article", "main", "section"}
_WS_RE = re.compile(r"\s+")
_BREAK_TAGS = _BLOCK_TAGS | {
    "div", "section", "article", "main", "header", "footer",
    "tr", "td", "th", "dt", "dd", "br", "hr", "ul", "ol", "dl", "table",
}
_INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "del", "dfn", "em",
    "font", "i", "ins", "kbd", "label", "mark", "q", "rb", "ruby", "s",
    "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr",
}

_CJK_KANA_RUN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3005\u30fc]+")
_NON_CJK_WORD_RE = re.compile(r"[^\s\u3000\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3005\u30fc]+")


def count_source_units(text: str, pair: LanguagePair | None = None) -> int:
    """Script-aware lexical unit counter for source prose."""
    source = text or ""
    if not source.strip():
        return 0
    if pair is not None:
        return pair.base.count_units(source)
    cjk_units = sum(max(1, (len(m.group(0)) + 1) // 2) for m in _CJK_KANA_RUN_RE.finditer(source))
    spaced_units = len(_NON_CJK_WORD_RE.findall(source))
    return cjk_units + spaced_units


def _fetch_package() -> Any:
    """Return the ``app.fetch`` facade module so module-level monkeypatches apply."""
    return sys.modules.get(__package__ or "")


def _count_source_units(text: str, pair: LanguagePair | None = None) -> int:
    """Invoke ``app.fetch.count_source_units`` late-bound so facade patches apply."""
    pkg = _fetch_package()
    fn = getattr(pkg, "count_source_units", count_source_units) if pkg is not None else count_source_units
    return int(fn(text, pair=pair))


def _clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
    text = re.sub(r"\[\s*(\d+)\s*\]", r"[\1]", text)
    return text.strip()


@dataclass(slots=True)
class _DomMetrics:
    trimmed_len: int
    starts_ws: bool
    ends_ws: bool
    raw_non_empty: bool
    desc_link_len: int
    child_count: int
    has_block_or_container_desc: bool
    desc_qual_p_count: int
    desc_qual_p_units: int
    direct_br_count: int


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    parent: _Node | None = None
    content: list[_Node | str] = field(default_factory=list)
    _metrics: _DomMetrics | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def classes(self) -> str:
        return f"{self.attrs.get('class', '')} {self.attrs.get('id', '')}"

    @property
    def children(self) -> list[_Node]:
        return [item for item in self.content if isinstance(item, _Node)]

    def _raw_text(self) -> str:
        parts: list[str] = []
        for item in self.content:
            if isinstance(item, _Node):
                if item.tag == "br":
                    parts.append(" ")
                    continue
                child_text = item._raw_text()
                if not child_text:
                    continue
                if item.tag in _BREAK_TAGS:
                    parts.append(" ")
                    parts.append(child_text)
                    parts.append(" ")
                else:
                    parts.append(child_text)
            else:
                parts.append(item)
        return "".join(parts)

    def all_text(self) -> str:
        return _WS_RE.sub(" ", self._raw_text()).strip()

    def find_all(self, tags: set[str]) -> Iterable[_Node]:
        for child in self.children:
            if child.tag in tags:
                yield child
            yield from child.find_all(tags)


def _merge_text_span(
    trimmed_len: int,
    starts_ws: bool,
    ends_ws: bool,
    raw_non_empty: bool,
    seg_len: int,
    seg_starts_ws: bool,
    seg_ends_ws: bool,
) -> tuple[int, bool, bool, bool]:
    if not raw_non_empty:
        return seg_len, seg_starts_ws, seg_ends_ws, True
    if trimmed_len == 0:
        trimmed_len = seg_len
    elif seg_len > 0:
        trimmed_len += seg_len + (1 if (ends_ws or seg_starts_ws) else 0)
    return trimmed_len, starts_ws, seg_ends_ws, True


def _measure_text_piece(item: str) -> tuple[int, bool, bool]:
    if (
        item.isascii()
        and "  " not in item
        and "\n" not in item
        and "\t" not in item
        and "\r" not in item
    ):
        seg_len = len(item.strip())
    else:
        seg_len = len(_WS_RE.sub(" ", item).strip())
    return seg_len, item[0].isspace(), item[-1].isspace()


def _child_qual_p_stats(item: _Node, cm: _DomMetrics, *, pair: LanguagePair | None) -> tuple[int, int]:
    if item.tag == "p" and cm.trimmed_len > 0:
        units = _count_source_units(item.all_text(), pair=pair)
        if units >= 8:
            return 1, units
    return 0, 0


def _merge_child_node_text(
    trimmed_len: int,
    starts_ws: bool,
    ends_ws: bool,
    raw_non_empty: bool,
    tag: str,
    cm: _DomMetrics,
) -> tuple[int, bool, bool, bool, int]:
    if tag == "br":
        if not raw_non_empty:
            return trimmed_len, True, True, True, 1
        return trimmed_len, starts_ws, True, True, 1
    if not cm.raw_non_empty:
        return trimmed_len, starts_ws, ends_ws, raw_non_empty, 0
    c_starts_ws = True if tag in _BREAK_TAGS else cm.starts_ws
    c_ends_ws = True if tag in _BREAK_TAGS else cm.ends_ws
    merged = _merge_text_span(
        trimmed_len, starts_ws, ends_ws, raw_non_empty,
        cm.trimmed_len, c_starts_ws, c_ends_ws,
    )
    return (*merged, 0)


def _metrics_for_node(node: _Node, *, pair: LanguagePair | None) -> _DomMetrics:
    trimmed_len = 0
    starts_ws = False
    ends_ws = False
    raw_non_empty = False
    desc_link_len = 0
    child_count = 0
    has_block_or_container_desc = False
    desc_qual_p_count = 0
    desc_qual_p_units = 0
    direct_br_count = 0

    for item in node.content:
        if isinstance(item, _Node):
            child_count += 1
            tag = item.tag
            cm = item._metrics
            assert cm is not None
            desc_link_len += cm.desc_link_len + (cm.trimmed_len if tag == "a" else 0)
            if tag in _BLOCK_OR_CONTAINER_TAGS or cm.has_block_or_container_desc:
                has_block_or_container_desc = True
            p_count, p_units = _child_qual_p_stats(item, cm, pair=pair)
            desc_qual_p_count += cm.desc_qual_p_count + p_count
            desc_qual_p_units += cm.desc_qual_p_units + p_units

            trimmed_len, starts_ws, ends_ws, raw_non_empty, br_inc = _merge_child_node_text(
                trimmed_len, starts_ws, ends_ws, raw_non_empty, tag, cm
            )
            direct_br_count += br_inc
        elif item:
            s_len, s_starts_ws, s_ends_ws = _measure_text_piece(item)
            trimmed_len, starts_ws, ends_ws, raw_non_empty = _merge_text_span(
                trimmed_len, starts_ws, ends_ws, raw_non_empty,
                s_len, s_starts_ws, s_ends_ws,
            )

    return _DomMetrics(
        trimmed_len=trimmed_len,
        starts_ws=starts_ws,
        ends_ws=ends_ws,
        raw_non_empty=raw_non_empty,
        desc_link_len=desc_link_len,
        child_count=child_count,
        has_block_or_container_desc=has_block_or_container_desc,
        desc_qual_p_count=desc_qual_p_count,
        desc_qual_p_units=desc_qual_p_units,
        direct_br_count=direct_br_count,
    )


def _compute_dom_metrics(root: _Node, *, pair: LanguagePair | None = None) -> list[_Node]:
    """Compute exact subtree metrics in one iterative bottom-up pass and return preorder nodes."""
    preorder: list[_Node] = []
    stack: list[_Node] = [root]
    while stack:
        curr = stack.pop()
        preorder.append(curr)
        children = [item for item in curr.content if isinstance(item, _Node)]
        for child in reversed(children):
            stack.append(child)

    for node in reversed(preorder):
        node._metrics = _metrics_for_node(node, pair=pair)
    return preorder


def _is_hidden_element(attrs: dict[str, str]) -> bool:
    if attrs.get("data-diglota-hidden") == "1":
        return True
    if "hidden" in attrs and attrs["hidden"].strip().lower() != "false":
        return True
    if attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    return False


class _TreeBuilder(HTMLParser):
    _VOID = frozenset({
        "br", "img", "hr", "meta", "link", "input", "source",
        "area", "base", "col", "embed", "track", "wbr",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]
        self._skip_stack: list[tuple[str, int]] = []
        self._in_json_ld = False
        self._json_ld_buf: list[str] = []
        self.json_ld_blocks: list[str] = []
        self._in_title = False
        self._title_buf: list[str] = []
        self.title_text: str | None = None
        self.script_count = 0

    def _handle_script_starttag(self, tag: str, attr_map: dict[str, str]) -> bool:
        if tag != "script":
            return False
        self.script_count += 1
        script_type = attr_map.get("type", "").split(";", 1)[0].strip().lower()
        if not self._skip_stack and script_type == "application/ld+json":
            self._in_json_ld = True
            self._json_ld_buf = []
            self._skip_stack.append((tag, len(self.stack)))
            return True
        return False

    def _handle_skipped_starttag(self, tag: str) -> bool:
        if not self._skip_stack:
            return False
        top_tag, top_depth = self._skip_stack[-1]
        # An unclosed <nav>/<aside> never legitimately wraps <article> or <main>.
        if top_tag in ("nav", "aside") and tag in _CONTAINER_RECOVERY_TAGS:
            while self._skip_stack and self._skip_stack[-1][0] in ("nav", "aside"):
                self._skip_stack.pop()
            return False
        if top_tag in _RUBY_SKIP_TAGS and tag in _RUBY_SIBLING_TAGS:
            # HTML5 allows omitting </rt> and </rp> before sibling ruby tags.
            while self._skip_stack and self._skip_stack[-1][0] in _RUBY_SKIP_TAGS:
                self._skip_stack.pop()
            return False
        if top_tag not in _RAW_SKIP_TAGS and tag == top_tag and tag not in self._VOID:
            self._skip_stack.append((tag, top_depth))
        return True

    def _should_drop_starttag(self, tag: str, attr_map: dict[str, str]) -> bool:
        if tag not in _DROP and not _is_hidden_element(attr_map):
            return False
        if tag not in self._VOID:
            self._skip_stack.append((tag, len(self.stack)))
        return True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if self._handle_script_starttag(tag, attr_map):
            return
        if self._handle_skipped_starttag(tag):
            return
        if self._should_drop_starttag(tag, attr_map):
            return

        if tag == "title" and self.title_text is None:
            self._in_title = True
            self._title_buf = []

        node = _Node(tag, attr_map, parent=self.stack[-1])
        self.stack[-1].content.append(node)
        if tag not in self._VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._in_json_ld and tag == "script":
            self._in_json_ld = False
            raw_json = "".join(self._json_ld_buf).strip()
            self._json_ld_buf = []
            if raw_json:
                self.json_ld_blocks.append(raw_json)
            if self._skip_stack and self._skip_stack[-1][0] == "script":
                self._skip_stack.pop()
            return

        if self._skip_stack:
            self._handle_skipped_endtag(tag)
            return

        if tag == "title" and self._in_title:
            self._in_title = False
            joined = _clean_text("".join(self._title_buf))
            self._title_buf = []
            if joined and self.title_text is None:
                self.title_text = joined

        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def _handle_skipped_endtag(self, tag: str) -> None:
        top_tag = self._skip_stack[-1][0]
        if top_tag in _RAW_SKIP_TAGS:
            if tag == top_tag:
                self._skip_stack.pop()
            return
        for idx in range(len(self._skip_stack) - 1, -1, -1):
            if self._skip_stack[idx][0] == tag:
                del self._skip_stack[idx:]
                return
        # Closing an open ancestor implicitly closes any unclosed skipped child inside it.
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == tag:
                while self._skip_stack and self._skip_stack[-1][1] > idx:
                    self._skip_stack.pop()
                del self.stack[idx:]
                return

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._json_ld_buf.append(data)
            return
        if self._skip_stack:
            return
        if self._in_title:
            self._title_buf.append(data)
        text = re.sub(r"\s+", " ", data)
        if text:
            self.stack[-1].content.append(text)


def _link_density(node: _Node) -> float:
    metrics = node._metrics
    if metrics is not None:
        total = metrics.trimmed_len
        if not total:
            return 1.0
        return min(metrics.desc_link_len / total, 1.0)
    total = len(node.all_text())
    if not total:
        return 1.0
    link_text = sum(len(a.all_text()) for a in node.find_all({"a"}))
    return min(link_text / total, 1.0)


def _walk_blocks(node: _Node, *, inside_main: bool = False) -> Iterable[_Node]:
    """Yield block elements in document order without descending into inline spans."""
    in_main = inside_main or (node.tag in {"article", "main"})
    for child in node.content:
        if not isinstance(child, _Node):
            continue
        if child.tag in {"header", "footer"}:
            if not in_main or _link_density(child) > 0.35:
                continue
            yield from _walk_blocks(child, inside_main=True)
            continue
        if child.tag in _BLOCK_TAGS:
            yield child
        elif child.tag not in _INLINE_TAGS:
            yield from _walk_blocks(child, inside_main=in_main)
