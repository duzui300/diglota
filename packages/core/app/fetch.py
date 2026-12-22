"""Fetching and reading the web.

Two jobs: turn a URL (or captured HTML) into the article text a human would say
was on the page, and extract readable chapters from local documents. Both are
dependency-free -- stdlib urllib, html.parser, zipfile, and ElementTree.
"""

from __future__ import annotations

import codecs
import io
import ipaddress as ipaddress
import json
import posixpath
import re
import socket as socket
import textwrap
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from . import net
from .languages import DEFAULT_PAIR, LanguagePair

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TIMEOUT = 30
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024
MIN_SOURCE_WORDS = 120

_HTML_CONTENT_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "application/xml",
    "text/xml",
    "text/plain",
)
_JSON_CONTENT_TYPES = (
    "application/json",
    "text/json",
    "text/plain",
    "*+json",
)

# Unconditionally non-prose elements. <header>, <footer>, and <form> are kept
# in the tree so article headers and ASP.NET full-page <form> wrappers survive.
_DROP = {
    "script", "style", "noscript", "svg", "iframe", "nav", "aside",
    "button", "select", "textarea", "template",
}
_RAW_SKIP_TAGS = {"script", "style", "noscript", "textarea", "template"}
_CONTAINER_RECOVERY_TAGS = {"article", "main"}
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
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "figcaption"}
_BLOCK_OR_CONTAINER_TAGS = _BLOCK_TAGS | {"div", "article", "main", "section"}
_CANDIDATE_TAGS = {"article", "main", "section", "div", "td", "form"}
_WS_RE = re.compile(r"\s+")
_BREAK_TAGS = _BLOCK_TAGS | {
    "div", "section", "article", "main", "header", "footer",
    "tr", "td", "th", "dt", "dd", "br", "hr", "ul", "ol", "dl", "table",
}
_INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "del", "dfn", "em",
    "font", "i", "ins", "kbd", "label", "mark", "q", "rp", "rt", "ruby", "s",
    "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr",
}
_SCHEME_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_HOST_PORT_PREFIX_RE = re.compile(r"^[a-zA-Z0-9.-]+:\d+$")

_CHARSET_ALIASES = {
    "iso-8859-1": "cp1252",
    "iso8859-1": "cp1252",
    "latin-1": "cp1252",
    "latin1": "cp1252",
    "l1": "cp1252",
    "us-ascii": "cp1252",
    "ascii": "cp1252",
}
_META_TAG_RE = re.compile(
    r"""<meta\b((?:[^>"']|"[^"]*"|'[^']*')*)>""",
    re.I,
)
_HTML_ATTR_RE = re.compile(
    r"""([a-zA-Z_:][a-zA-Z0-9_.:-]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?"""
)
_CONTENT_CHARSET_RE = re.compile(
    r"""(?:^|[;\s])charset\s*=\s*["']?\s*([a-zA-Z0-9._-]+)""",
    re.I,
)
_XML_ENCODING_RE = re.compile(
    r"<\?xml\b[^>]*?\bencoding\s*=\s*[\"']([a-zA-Z0-9._-]+)[\"']",
    re.I,
)

_BOT_BODY_MARKERS = (
    "just a moment...",
    "challenge-platform",
    "cf-browser-verification",
    "cf-turnstile",
    "attention required! | cloudflare",
    "checking your browser",
    "geo.captcha-delivery.com",
    "datadome",
    "perimeterx",
    "_pxcaptcha",
    "enable javascript and cookies to continue",
    "verify you are human",
)
_PAYWALL_MARKERS = (
    "subscribe to continue reading",
    "subscription required",
    "already a subscriber",
    "sign in to continue reading",
    "become a member to read",
    "members-only story",
    "metered-paywall",
    "paywall-overlay",
    "regwall",
)
_SPA_ROOT_RE = re.compile(
    r"""id\s*=\s*["'](?:__next|root|app|__nuxt|svelte)["']""",
    re.I,
)


class FetchError(RuntimeError):
    """The page could not be retrieved or understood."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "network",
        status_code: int | None = None,
        retryable: bool = False,
        suggest_extension: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retryable = retryable
        self.suggest_extension = suggest_extension


_is_disallowed_ip = net.is_disallowed_ip


def _validate_public_url(url: str, *, resolve_dns: bool = True) -> urllib.parse.ParseResult:
    """Reject non-http(s) schemes and private/loopback/link-local SSRF targets."""
    try:
        validated = net.validate_public_url(url, resolve_dns=resolve_dns)
    except net.NetError as exc:
        raise FetchError(
            str(exc),
            code=exc.code,
            status_code=exc.status_code,
            retryable=exc.retryable,
        ) from None
    return validated.parsed


def _normalize_fetch_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned or cleaned.startswith("//"):
        raise FetchError(f"not a usable URL: {url!r}", code="invalid_url")
    if _SCHEME_PREFIX_RE.match(cleaned):
        scheme = cleaned.split(":", 1)[0].lower()
        if scheme not in ("http", "https"):
            raise FetchError(f"not a usable URL: {url!r}", code="invalid_url")
        return cleaned
    head = cleaned.split("/", 1)[0]
    if ":" in head and not _HOST_PORT_PREFIX_RE.match(head):
        raise FetchError(f"not a usable URL: {url!r}", code="invalid_url")
    return "https://" + cleaned


def _sanitize_http_url(url: str | None) -> str | None:
    cleaned = (url or "").strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n")):
        return None
    try:
        parsed = urllib.parse.urlparse(cleaned)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    return cleaned


def _lookup_charset(name: str | None) -> str | None:
    if not name:
        return None
    cleaned = name.strip().strip("\"'").lower()
    if not cleaned:
        return None
    mapped = _CHARSET_ALIASES.get(cleaned, cleaned)
    try:
        info = codecs.lookup(mapped)
        if not getattr(info, "_is_text_encoding", True):
            return None
        b"a".decode(info.name, "replace")
        return info.name
    except (LookupError, TypeError, ValueError):
        return None


def _sniff_meta_charset(head_ascii: str) -> str | None:
    for tag_match in _META_TAG_RE.finditer(head_ascii):
        attrs: dict[str, str] = {}
        for attr_match in _HTML_ATTR_RE.finditer(tag_match.group(1)):
            key = attr_match.group(1).lower()
            val = (
                attr_match.group(2)
                if attr_match.group(2) is not None
                else attr_match.group(3)
                if attr_match.group(3) is not None
                else attr_match.group(4) or ""
            )
            if key not in attrs:
                attrs[key] = val
        if "charset" in attrs:
            codec = _lookup_charset(attrs["charset"])
            if codec is not None:
                return codec
        elif attrs.get("http-equiv", "").strip().lower() == "content-type" and "content" in attrs:
            cs_match = _CONTENT_CHARSET_RE.search(attrs["content"])
            if cs_match:
                codec = _lookup_charset(cs_match.group(1))
                if codec is not None:
                    return codec
    for xml_match in _XML_ENCODING_RE.finditer(head_ascii):
        codec = _lookup_charset(xml_match.group(1))
        if codec is not None:
            return codec
    return None


def decode_html_bytes(raw: bytes, header_charset: str | None = None) -> str:
    """Decode HTML bytes using BOM -> HTTP charset -> meta/XML sniff -> UTF-8 -> cp1252."""
    if not raw:
        return ""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", "replace")
    if raw.startswith(b"\xff\xfe\x00\x00"):
        return raw[4:].decode("utf-32-le", "replace")
    if raw.startswith(b"\x00\x00\xfe\xff"):
        return raw[4:].decode("utf-32-be", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")

    codec = _lookup_charset(header_charset)
    if codec is not None:
        return raw.decode(codec, "replace")

    head_ascii = raw[:4096].decode("ascii", "ignore")
    sniffed = _sniff_meta_charset(head_ascii)
    if sniffed is not None:
        return raw.decode(sniffed, "replace")

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252")
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace")


def _diagnose_http_error(exc: net.NetError) -> FetchError:
    status = exc.status_code
    headers = exc.headers or {}
    snippet = (exc.body or b"")[:32768].decode("utf-8", "replace").lower()

    has_cf_header = bool(headers.get("cf-mitigated")) or (
        "cloudflare" in headers.get("server", "").lower() and status in (403, 429, 503)
    )
    has_bot_header = any(
        k in headers for k in ("x-datadome", "x-px", "x-akamai-transformed")
    ) or "datadome" in headers.get("server", "").lower()
    has_bot_body = any(marker in snippet for marker in _BOT_BODY_MARKERS)

    if status in (403, 429, 503) and (has_cf_header or has_bot_header or has_bot_body):
        return FetchError(
            f"the site blocked automated fetching with a bot challenge (HTTP {status}) -- "
            "capture it with the Diglota browser extension or paste the text",
            code="bot_challenge",
            status_code=status,
            retryable=(status in (429, 503)),
            suggest_extension=True,
        )

    if status in (401, 402) or (status == 403 and any(m in snippet for m in _PAYWALL_MARKERS)):
        return FetchError(
            f"this page requires login or a subscription (HTTP {status}) -- "
            "capture it from your logged-in tab with the Diglota browser extension or paste the text",
            code="paywall",
            status_code=status,
            retryable=False,
            suggest_extension=True,
        )

    if status in (403, 429):
        return FetchError(
            f"the site returned HTTP {status} -- try capturing it with the Diglota browser extension or pasting the text",
            code="http_error",
            status_code=status,
            retryable=(status == 429),
            suggest_extension=True,
        )

    return FetchError(
        str(exc),
        code=exc.code,
        status_code=status,
        retryable=exc.retryable,
    )


def fetch_url(
    url: str,
    *,
    proxy: str | None = None,
    timeout: int = TIMEOUT,
    accept_language: str | None = None,
    pair: LanguagePair | None = None,
) -> tuple[str, str]:
    """GET a public HTTP(S) URL with SSRF, DNS-pinning, and response-size safeguards."""
    cleaned = _normalize_fetch_url(url)
    lang_header = accept_language or (pair or DEFAULT_PAIR).accept_language
    policy = net.HttpPolicy(
        proxy=proxy,
        allow_private=False,
        pin_dns=True,
        use_ephemeral_cookies=True,
        max_wire_bytes=MAX_RESPONSE_BYTES,
        max_decompressed_bytes=MAX_DECOMPRESSED_BYTES,
        per_attempt_timeout=float(timeout),
        total_deadline=max(float(timeout) * 2.0, 60.0),
        max_attempts=3,
    )
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": lang_header,
        "Accept-Encoding": net.supported_accept_encoding(),
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
    }
    try:
        response = net.http_request(
            cleaned,
            method="GET",
            headers=headers,
            policy=policy,
            allowed_content_types=_HTML_CONTENT_TYPES,
        )
    except net.NetError as exc:
        if exc.code == "http_error" and exc.status_code in (401, 402, 403, 429, 503):
            raise _diagnose_http_error(exc) from None
        raise FetchError(
            str(exc),
            code=exc.code,
            status_code=exc.status_code,
            retryable=exc.retryable,
        ) from None

    return decode_html_bytes(response.body, response.charset_hint), response.url


def fetch_json(url: str, *, proxy: str | None = None, timeout: int = 20) -> Any:
    cleaned = _normalize_fetch_url(url)
    policy = net.HttpPolicy(
        proxy=proxy,
        allow_private=False,
        pin_dns=True,
        use_ephemeral_cookies=True,
        max_wire_bytes=MAX_RESPONSE_BYTES,
        max_decompressed_bytes=MAX_DECOMPRESSED_BYTES,
        per_attempt_timeout=float(timeout),
        total_deadline=max(float(timeout) * 2.0, 40.0),
        max_attempts=3,
    )
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain;q=0.8, */*;q=0.5",
        "Accept-Encoding": net.supported_accept_encoding(),
    }
    try:
        response = net.http_request(
            cleaned,
            method="GET",
            headers=headers,
            policy=policy,
            allowed_content_types=_JSON_CONTENT_TYPES,
        )
    except net.NetError as exc:
        raise FetchError(
            str(exc),
            code=exc.code,
            status_code=exc.status_code,
            retryable=exc.retryable,
        ) from None
    text = decode_html_bytes(response.body, response.charset_hint)
    return json.loads(text)


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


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
                desc_link_len += cm.desc_link_len
                if tag == "a":
                    desc_link_len += cm.trimmed_len
                if tag in _BLOCK_OR_CONTAINER_TAGS or cm.has_block_or_container_desc:
                    has_block_or_container_desc = True
                desc_qual_p_count += cm.desc_qual_p_count
                desc_qual_p_units += cm.desc_qual_p_units
                if tag == "p" and cm.trimmed_len > 0:
                    units = count_source_units(item.all_text(), pair=pair)
                    if units >= 8:
                        desc_qual_p_count += 1
                        desc_qual_p_units += units

                if tag == "br":
                    direct_br_count += 1
                    if not raw_non_empty:
                        raw_non_empty = True
                        starts_ws = True
                        ends_ws = True
                    else:
                        ends_ws = True
                    continue

                if not cm.raw_non_empty:
                    continue

                if tag in _BREAK_TAGS:
                    c_len = cm.trimmed_len
                    c_starts_ws = True
                    c_ends_ws = True
                else:
                    c_len = cm.trimmed_len
                    c_starts_ws = cm.starts_ws
                    c_ends_ws = cm.ends_ws

                if not raw_non_empty:
                    raw_non_empty = True
                    trimmed_len = c_len
                    starts_ws = c_starts_ws
                    ends_ws = c_ends_ws
                else:
                    if trimmed_len == 0:
                        trimmed_len = c_len
                    elif c_len > 0:
                        trimmed_len += c_len + (1 if (ends_ws or c_starts_ws) else 0)
                    ends_ws = c_ends_ws
            else:
                if not item:
                    continue
                if (
                    item.isascii()
                    and "  " not in item
                    and "\n" not in item
                    and "\t" not in item
                    and "\r" not in item
                ):
                    s_len = len(item.strip())
                else:
                    s_len = len(_WS_RE.sub(" ", item).strip())
                s_starts_ws = item[0].isspace()
                s_ends_ws = item[-1].isspace()
                if not raw_non_empty:
                    raw_non_empty = True
                    trimmed_len = s_len
                    starts_ws = s_starts_ws
                    ends_ws = s_ends_ws
                else:
                    if trimmed_len == 0:
                        trimmed_len = s_len
                    elif s_len > 0:
                        trimmed_len += s_len + (1 if (ends_ws or s_starts_ws) else 0)
                    ends_ws = s_ends_ws

        node._metrics = _DomMetrics(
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

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag == "script":
            self.script_count += 1
            script_type = attr_map.get("type", "").split(";", 1)[0].strip().lower()
            if not self._skip_stack and script_type == "application/ld+json":
                self._in_json_ld = True
                self._json_ld_buf = []
                self._skip_stack.append((tag, len(self.stack)))
                return

        if self._skip_stack:
            top_tag, top_depth = self._skip_stack[-1]
            # An unclosed <nav>/<aside> never legitimately wraps <article> or <main>.
            if top_tag in ("nav", "aside") and tag in _CONTAINER_RECOVERY_TAGS:
                while self._skip_stack and self._skip_stack[-1][0] in ("nav", "aside"):
                    self._skip_stack.pop()
            else:
                if top_tag not in _RAW_SKIP_TAGS and tag == top_tag and tag not in self._VOID:
                    self._skip_stack.append((tag, top_depth))
                return

        if tag in _DROP or _is_hidden_element(attr_map):
            if tag not in self._VOID:
                self._skip_stack.append((tag, len(self.stack)))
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

            body = obj.get("articleBody")
            has_body = isinstance(body, str) and bool(body.strip())
            raw_headline = obj.get("headline")
            has_headline = isinstance(raw_headline, str) and bool(raw_headline.strip())
            types = _jsonld_types(obj)
            rank = 0
            if types & _ARTICLE_JSONLD_TYPES:
                rank = 2
            elif "webpage" in types:
                rank = 1
            elif has_body or has_headline:
                rank = 1
            if rank == 0:
                continue
            if has_body:
                rank += 1
            if rank > best_rank:
                best_rank = rank
                headline = raw_headline or obj.get("name")
                best = {
                    "headline": _clean_text(headline) if isinstance(headline, str) and headline.strip() else None,
                    "author": _jsonld_author(obj.get("author")),
                    "url": _jsonld_url(obj),
                    "article_body": body.strip() if isinstance(body, str) and has_body else None,
                }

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
        out.extend(seg for seg in _extract_br_segments(node) if count_source_units(seg, pair=pair) >= 5)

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
            out.extend(seg for seg in _extract_br_segments(div) if count_source_units(seg, pair=pair) >= 5)
        else:
            text = _clean_text(div.all_text())
            if count_source_units(text, pair=pair) >= 5:
                out.append(text)
    return out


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
    words = sum(count_source_units(b["text"], pair=pair) for b in paragraphs)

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

    candidates: list[tuple[float, _Node]] = []
    for node in preorder:
        if node is not root and node.tag not in _CANDIDATE_TAGS:
            continue
        metrics = node._metrics
        assert metrics is not None
        if metrics.desc_qual_p_count < 2:
            continue
        score = float(metrics.desc_qual_p_units * 5)
        score += _POSITIVE.get(node.tag, 0)
        score *= 1.0 - _link_density(node)
        hint = node.classes
        if _POSITIVE_HINT.search(hint):
            score *= 1.35
        if _NEGATIVE_HINT.search(hint):
            score *= 0.25
        score -= metrics.child_count * 2
        candidates.append((score, node))

    def _extract_candidate(best: _Node) -> dict[str, Any]:
        raw_blocks: list[dict[str, str]] = []
        for node in _walk_blocks(best, inside_main=(best.tag in {"article", "main"})):
            text = _clean_text(node.all_text())
            if not text:
                continue
            if _link_density(node) > 0.55:
                continue
            kind = "h" if node.tag in {"h1", "h2", "h3", "h4"} else "p"
            if kind == "p" and count_source_units(text, pair=pair) < 5:
                continue
            if kind == "h" and len(text) < 2:
                continue
            raw_blocks.append({"kind": kind, "text": text})

        norm = normalize_blocks(
            raw_blocks,
            title=title,
            byline=byline,
            min_words=min_words,
            pair=pair,
            drop_citations=True,
            dedupe=True,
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
                    combined,
                    title=title,
                    byline=byline,
                    min_words=min_words,
                    pair=pair,
                    drop_citations=True,
                    dedupe=True,
                )
                if combined_norm["words"] > norm["words"]:
                    norm = combined_norm
        return norm

    normalized: dict[str, Any] | None = None
    if candidates:
        best = max(candidates, key=lambda item: item[0])[1]
        normalized = _extract_candidate(best)

    if normalized is None or not normalized["meets_min_words"]:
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
                            units = count_source_units(seg, pair=pair)
                            if units >= 8:
                                c_count += 1
                                c_units += units
                    elif cm.trimmed_len > 0:
                        text = _clean_text(item.all_text())
                        units = count_source_units(text, pair=pair)
                        if units >= 8:
                            c_count += 1
                            c_units += units
            if c_count:
                nid = id(node)
                desc_leaf_counts[nid] = c_count
                desc_leaf_units[nid] = c_units

        br_candidates: list[tuple[float, _Node]] = []
        for node in preorder:
            if node is not root and node.tag not in _CANDIDATE_TAGS:
                continue
            metrics = node._metrics
            assert metrics is not None
            nid = id(node)
            seg_count = desc_leaf_counts.get(nid, 0)
            seg_units = desc_leaf_units.get(nid, 0)
            if metrics.direct_br_count >= 2:
                for seg in _extract_br_segments(node):
                    units = count_source_units(seg, pair=pair)
                    if units >= 8:
                        seg_count += 1
                        seg_units += units
            if seg_count < 2:
                continue
            score = float(seg_units * 5)
            score += _POSITIVE.get(node.tag, 0)
            score *= 1.0 - _link_density(node)
            hint = node.classes
            if _POSITIVE_HINT.search(hint):
                score *= 1.35
            if _NEGATIVE_HINT.search(hint):
                score *= 0.25
            score -= metrics.child_count * 2
            br_candidates.append((score, node))
        if br_candidates:
            best_br = max(br_candidates, key=lambda item: item[0])[1]
            br_norm = _extract_candidate(best_br)
            if normalized is None or br_norm["words"] > normalized["words"]:
                normalized = br_norm

    if (normalized is None or not normalized["meets_min_words"]) and json_ld.get("article_body"):
        ld_chunks = split_paragraphs(json_ld["article_body"])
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
        if ld_norm["meets_min_words"]:
            normalized = ld_norm
            warnings.append("extracted body text from structured JSON-LD metadata")

    if normalized is None:
        raise _diagnose_short_html(html_text, words=0, json_ld=json_ld, builder=builder)

    if not normalized["meets_min_words"]:
        raise _diagnose_short_html(
            html_text,
            words=normalized["words"],
            json_ld=json_ld,
            builder=builder,
        )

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


def _looks_like_headline(line: str) -> bool:
    stripped = line.strip()
    return 3 < len(stripped) <= 120 and not stripped.endswith(
        (".", "!", "?", ":", ",", ";", "。", "！", "？")
    )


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


def _clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
    text = re.sub(r"\[\s*(\d+)\s*\]", r"[\1]", text)
    return text.strip()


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


_DATE_WORDS = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)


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


MAX_LOCAL_FILE_BYTES = 10 * 1024 * 1024
MAX_EPUB_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_EPUB_CHAPTERS = 200
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")

_DIGLOT_MARKER_RE = re.compile(
    r"(?:diglot/1|###\s+Article\s+(?:Identification|Confirmation|Info|Preview)|^##\s+Read\b)",
    re.I | re.M,
)


def _decode_text_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", "replace")
    if raw.startswith(b"\xff\xfe\x00\x00"):
        return raw[4:].decode("utf-32-le", "replace")
    if raw.startswith(b"\x00\x00\xfe\xff"):
        return raw[4:].decode("utf-32-be", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _title_from_filename(filename: str) -> str:
    stem = Path(filename or "document").stem
    cleaned = re.sub(r"[_\-]+", " ", stem).strip()
    return cleaned or "Untitled"


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _safe_zip_path(name: str) -> str:
    raw = (name or "").replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("~") or _WIN_DRIVE_RE.match(raw):
        raise FetchError("EPUB contains an unsafe path", code="invalid_file")
    clean = posixpath.normpath(raw)
    if (
        clean in ("", ".", "..")
        or clean.startswith("../")
        or clean.startswith("/")
        or _WIN_DRIVE_RE.match(clean)
    ):
        raise FetchError("EPUB contains a path traversal entry", code="invalid_file")
    return clean


def _read_zip_member_bounded(
    zf: zipfile.ZipFile, member_name: str, remaining_budget: int
) -> bytes:
    if remaining_budget <= 0:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
    try:
        info = zf.getinfo(member_name)
    except KeyError as exc:
        raise FetchError(f"EPUB is missing expected entry: {member_name}", code="invalid_file") from exc
    if info.file_size > remaining_budget:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > remaining_budget:
                raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
            chunks.append(chunk)
    return b"".join(chunks)


def _extract_epub_xhtml(
    xhtml_text: str, *, pair: LanguagePair | None = None
) -> tuple[str | None, str, int]:
    builder = _TreeBuilder()
    try:
        builder.feed(xhtml_text)
        builder.close()
    except Exception as exc:
        raise FetchError(f"could not parse EPUB chapter markup: {exc}", code="parse_error") from None

    root = builder.root
    body = next(iter(root.find_all({"body"})), root)

    heading_title: str | None = None
    for htag in ("h1", "h2", "h3"):
        found = next(iter(body.find_all({htag})), None)
        if found is not None:
            candidate = _clean_text(found.all_text())
            if candidate and len(candidate) <= 180:
                heading_title = candidate
                break
    if not heading_title and builder.title_text:
        candidate = _clean_text(builder.title_text)
        if candidate and len(candidate) <= 180:
            heading_title = candidate

    parts: list[str] = []
    seen: set[str] = set()
    for node in _walk_blocks(body, inside_main=True):
        text = _clean_text(node.all_text())
        if not text or text in seen:
            continue
        seen.add(text)
        if node.tag in {"h1", "h2", "h3", "h4"} and len(text) <= 140:
            if heading_title and text == heading_title and not parts:
                continue
            parts.append(f"## {text}")
        else:
            parts.append(text)

    if not parts:
        fallback = _clean_text(body.all_text())
        if fallback:
            parts.append(fallback)

    joined = "\n\n".join(parts)
    words = count_source_units(joined, pair=pair)
    return heading_title, joined, words


def _extract_epub(
    filename: str, raw: bytes, *, pair: LanguagePair | None = None
) -> dict[str, Any]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise FetchError("this file is not a valid EPUB archive", code="invalid_file") from None

    with zf:
        total_declared = 0
        member_lookup: dict[str, str] = {}
        for info in zf.infolist():
            clean_name = _safe_zip_path(info.filename)
            total_declared += max(0, int(info.file_size))
            if total_declared > MAX_EPUB_UNCOMPRESSED_BYTES:
                raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit", code="too_large")
            member_lookup[clean_name] = info.filename
            member_lookup[clean_name.lower()] = info.filename

        budget = MAX_EPUB_UNCOMPRESSED_BYTES

        def read_entry(path: str) -> bytes:
            nonlocal budget
            clean = _safe_zip_path(path)
            actual = member_lookup.get(clean) or member_lookup.get(clean.lower())
            if actual is None:
                raise FetchError(f"EPUB is missing {clean}", code="invalid_file")
            data = _read_zip_member_bounded(zf, actual, budget)
            budget -= len(data)
            return data

        container_xml = read_entry("META-INF/container.xml")
        try:
            container_root = ET.fromstring(container_xml)
        except ET.ParseError:
            raise FetchError("EPUB META-INF/container.xml is malformed", code="invalid_file") from None

        opf_path = ""
        for elem in container_root.iter():
            if _local_tag(elem.tag) == "rootfile":
                opf_path = (elem.attrib.get("full-path") or "").strip()
                if opf_path:
                    break
        if not opf_path:
            raise FetchError("EPUB container.xml does not specify a package OPF file", code="invalid_file")
        opf_path = _safe_zip_path(urllib.parse.unquote(opf_path))
        opf_dir = posixpath.dirname(opf_path)

        opf_xml = read_entry(opf_path)
        try:
            opf_root = ET.fromstring(opf_xml)
        except ET.ParseError:
            raise FetchError("EPUB package OPF XML is malformed", code="invalid_file") from None

        book_title = ""
        manifest: dict[str, tuple[str, str]] = {}
        spine_ids: list[str] = []

        for elem in opf_root.iter():
            tag = _local_tag(elem.tag)
            if tag == "title" and not book_title and (elem.text or "").strip():
                book_title = _clean_text(elem.text or "")
            elif tag == "item":
                item_id = (elem.attrib.get("id") or "").strip()
                href = urllib.parse.unquote((elem.attrib.get("href") or "").strip())
                media_type = (elem.attrib.get("media-type") or "").strip().lower()
                if item_id and href:
                    joined = posixpath.join(opf_dir, href) if opf_dir else href
                    manifest[item_id] = (_safe_zip_path(joined), media_type)
            elif tag == "itemref":
                idref = (elem.attrib.get("idref") or "").strip()
                if idref:
                    spine_ids.append(idref)

        book_title = book_title or _title_from_filename(filename)

        chapters: list[dict[str, Any]] = []
        fallback_chapters: list[dict[str, Any]] = []
        for idref in spine_ids:
            if len(chapters) >= MAX_EPUB_CHAPTERS:
                break
            entry = manifest.get(idref)
            if not entry:
                continue
            href, media_type = entry
            is_html = (
                "html" in media_type
                or href.lower().endswith((".xhtml", ".html", ".htm"))
            )
            if not is_html:
                continue
            try:
                chapter_bytes = read_entry(href)
            except FetchError as exc:
                if "size limit" in str(exc).lower() or "traversal" in str(exc).lower() or "unsafe" in str(exc).lower():
                    raise
                continue
            xhtml = _decode_text_bytes(chapter_bytes)
            ch_heading, ch_text, words = _extract_epub_xhtml(xhtml, pair=pair)
            if words == 0:
                continue
            ch_title = ch_heading or f"Chapter {len(chapters) + 1}"
            preview = textwrap.shorten(
                " ".join(ch_text.replace("## ", "").split()), width=180, placeholder=" ..."
            )
            record = {
                "index": len(chapters),
                "title": ch_title,
                "words": words,
                "preview": preview,
                "text": ch_text,
            }
            if words >= 20:
                chapters.append(record)
            else:
                fallback_chapters.append(record)

        if not chapters and fallback_chapters:
            chapters = [
                {**item, "index": idx}
                for idx, item in enumerate(fallback_chapters[:MAX_EPUB_CHAPTERS])
            ]
        if not chapters:
            raise FetchError("no readable chapters found in this EPUB", code="too_short")

    return {
        "title": book_title,
        "kind": "epub",
        "is_diglot": False,
        "chapters": chapters,
    }


def extract_local_document(
    filename: str, raw: bytes, *, pair: LanguagePair | None = None
) -> dict[str, Any]:
    """Extract readable text and chapters from a local ``.epub``, ``.txt``, or ``.md`` file."""
    if not raw:
        raise FetchError("the uploaded file is empty", code="invalid_file")
    if len(raw) > MAX_LOCAL_FILE_BYTES:
        raise FetchError(
            f"file is too large ({len(raw) // (1024 * 1024)} MiB; limit is {MAX_LOCAL_FILE_BYTES // (1024 * 1024)} MiB)",
            code="too_large",
        )

    ext = Path(filename or "").suffix.lower()
    if ext == ".epub":
        return _extract_epub(filename, raw, pair=pair)

    if ext in (".txt", ".md", ".markdown"):
        text = _decode_text_bytes(raw).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise FetchError("the file contains no readable text", code="too_short")
        title: str | None = None
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            heading = re.match(r"^#\s+(.*?)\s*#*$", stripped)
            if heading:
                title = _clean_text(heading.group(1))
                break
            art_title = re.match(r"^[-*]\s*\*\*Article Title:?\*\*:?\s*(.+)$", stripped, re.I)
            if art_title:
                title = _clean_text(art_title.group(1))
                break
        title = title or _title_from_filename(filename)
        words = count_source_units(text, pair=pair)
        preview = textwrap.shorten(" ".join(text.split()), width=180, placeholder=" ...")
        is_diglot = ext in (".md", ".markdown") and bool(_DIGLOT_MARKER_RE.search(text))
        return {
            "title": title,
            "kind": "md" if ext in (".md", ".markdown") else "txt",
            "is_diglot": is_diglot,
            "chapters": [
                {
                    "index": 0,
                    "title": title,
                    "words": words,
                    "preview": preview,
                    "text": text,
                }
            ],
        }

    raise FetchError("unsupported file type; choose a .epub, .txt, or .md file", code="unsupported_type")
