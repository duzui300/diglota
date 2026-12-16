"""Fetching and reading the web.

Two jobs: turn a URL into the article text a human would say was on the page,
and search for candidate articles by topic. Both are dependency-free -- urllib
and html.parser -- because pulling in requests + BeautifulSoup + readability
to do this would triple the app's install size for a few hundred lines.

The extractor is a small readability clone. It builds a tree, scores every
container by how much paragraph text sits inside it while penalising link
density (which is what separates an article body from a nav bar or a list of
related links), and takes the winner. It is not as good as readability-lxml.
It is good enough for essays and blog posts, which is what this app reads.

Network note: on this machine outbound requests must go through the local
proxy; direct connections time out. The proxy is a setting, not a constant.
"""

from __future__ import annotations

import gzip
import html
import io
import ipaddress
import json
import posixpath
import re
import socket
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable

from .languages import DEFAULT_PAIR, LanguagePair

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TIMEOUT = 30
MAX_RESPONSE_BYTES = 5 * 1024 * 1024        # 5 MiB wire cap
MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024   # 20 MiB decompression cap

# Elements that never contain article prose.
_DROP = {"script", "style", "noscript", "svg", "form", "iframe", "nav", "aside",
         "footer", "header", "button", "select", "textarea", "template"}
# Elements that suggest a container is the article body.
_POSITIVE = {"article": 40, "main": 25, "section": 5}
# Class/id fragments that suggest a container is the article body...
_POSITIVE_HINT = re.compile(
    r"article|post|content|entry|story|prose|body|markdown|text|blog", re.I
)
# ...and ones that suggest it is not.
_NEGATIVE_HINT = re.compile(
    r"comment|share|related|sidebar|promo|newsletter|subscribe|footer|header|"
    r"nav|menu|social|advert|breadcrumb|meta|byline|tags|cookie|banner",
    re.I,
)
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "figcaption"}


class FetchError(RuntimeError):
    """The page could not be retrieved or understood."""


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #


# Fake-IP ranges used by transparent TUN proxies (Clash / Clash Verge Rev /
# Mihomo / Sing-box / Surge): public hostnames resolve into these ranges while
# actual routing happens at the TUN layer. Allowed only for DNS-resolved public
# hostnames, never for raw IP literals or loopback/RFC1918/metadata ranges.
_TUN_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fc00::/18"),
)


def _is_tun_fake_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip in net for net in _TUN_FAKE_IP_NETWORKS)


def _is_disallowed_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_tun_fake_ip: bool = False,
) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if allow_tun_fake_ip and _is_tun_fake_ip(ip):
        return False
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


_NUMERIC_IPV4_PART_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[0-9]+)$")


def _is_nonstandard_ipv4_literal(host: str) -> bool:
    """Detect decimal, hex, octal, or short dotted IPv4 host literals."""
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return False
    return all(_NUMERIC_IPV4_PART_RE.match(part) is not None for part in parts)


def _validate_public_url(url: str, *, resolve_dns: bool = True) -> urllib.parse.ParseResult:
    """Reject non-http(s) schemes and private/loopback/link-local SSRF targets."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise FetchError(f"not a usable URL: {url!r}")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise FetchError("refusing to fetch a local or private network address")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if _is_disallowed_ip(ip, allow_tun_fake_ip=False):
            raise FetchError("refusing to fetch a local or private network address")
        return parsed
    if _is_nonstandard_ipv4_literal(host):
        raise FetchError("refusing to fetch a local or private network address")
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                       type=socket.SOCK_STREAM)
        except OSError:
            # Let urllib report DNS failure with its normal error path.
            return parsed
        for info in infos:
            addr = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(addr.split("%", 1)[0])
            except ValueError:
                continue
            if _is_disallowed_ip(resolved_ip, allow_tun_fake_ip=True):
                raise FetchError("refusing to fetch a local or private network address")
    return parsed


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, resolve_dns: bool = True) -> None:
        super().__init__()
        self._resolve_dns = resolve_dns

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_public_url(newurl, resolve_dns=self._resolve_dns)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_bounded(stream: Any, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise FetchError("the page is too large to import")
        chunks.append(chunk)
    return b"".join(chunks)


def _decompress_bounded(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower()
    if "gzip" in enc:
        with gzip.GzipFile(fileobj=__import__("io").BytesIO(raw)) as gz:
            return _read_bounded(gz, MAX_DECOMPRESSED_BYTES)
    if "deflate" in enc:
        for wbits in (-zlib.MAX_WBITS, zlib.MAX_WBITS):
            try:
                decomp = zlib.decompressobj(wbits)
                out = decomp.decompress(raw, MAX_DECOMPRESSED_BYTES + 1)
                if len(out) > MAX_DECOMPRESSED_BYTES:
                    raise FetchError("the page is too large to import")
                return out
            except zlib.error:
                continue
        raise FetchError("could not decode compressed response")
    return raw


def _opener(proxy: str | None):
    handlers: list[Any] = [_SafeRedirectHandler(resolve_dns=not bool(proxy))]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def fetch_url(url: str, *, proxy: str | None = None, timeout: int = TIMEOUT,
              accept_language: str | None = None,
              pair: LanguagePair | None = None) -> tuple[str, str]:
    """GET a public HTTP(S) URL with SSRF and response-size safeguards."""
    cleaned = (url or "").strip()
    if "://" not in cleaned:
        cleaned = "https://" + cleaned
    _validate_public_url(cleaned, resolve_dns=not bool(proxy))
    lang_header = accept_language or (pair or DEFAULT_PAIR).accept_language

    request = urllib.request.Request(
        cleaned,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": lang_header,
            "Accept-Encoding": "gzip, deflate",
        },
    )
    try:
        with _opener(proxy).open(request, timeout=timeout) as response:
            raw = _read_bounded(response, MAX_RESPONSE_BYTES)
            final = response.geturl()
            encoding = response.headers.get("Content-Encoding", "")
            raw = _decompress_bounded(raw, encoding)
            charset = response.headers.get_content_charset() or "utf-8"
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        raise FetchError(f"the site returned HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise FetchError(f"could not reach the site: {exc.reason}") from None
    except Exception as exc:
        raise FetchError(f"could not reach the site: {type(exc).__name__}: {exc}") from None

    try:
        return raw.decode(charset, "replace"), final
    except LookupError:
        return raw.decode("utf-8", "replace"), final


def fetch_json(url: str, *, proxy: str | None = None, timeout: int = 20) -> Any:
    text, _ = fetch_url(url, proxy=proxy, timeout=timeout)
    return json.loads(text)


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    parent: "_Node | None" = None
    # Children and text interleaved in document order, because "<p>see <b>this</b>
    # now</p>" has to come back as "see this now" and a separate list of child
    # nodes cannot express that.
    content: list["_Node | str"] = field(default_factory=list)

    @property
    def classes(self) -> str:
        return f"{self.attrs.get('class', '')} {self.attrs.get('id', '')}"

    @property
    def children(self) -> list["_Node"]:
        return [item for item in self.content if isinstance(item, _Node)]

    def all_text(self) -> str:
        parts: list[str] = []
        for item in self.content:
            parts.append(item.all_text() if isinstance(item, _Node) else item)
        return " ".join(p for p in parts if p)

    def find_all(self, tags: set[str]) -> Iterable["_Node"]:
        for child in self.children:
            if child.tag in tags:
                yield child
            yield from child.find_all(tags)


class _TreeBuilder(HTMLParser):
    _VOID = {"br", "img", "hr", "meta", "link", "input", "source", "area", "base", "col", "embed", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROP:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        node = _Node(tag, {k: (v or "") for k, v in attrs}, parent=self.stack[-1])
        self.stack[-1].content.append(node)
        if tag not in self._VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        text = re.sub(r"\s+", " ", data)
        if text.strip():
            self.stack[-1].content.append(text)


def _link_density(node: _Node) -> float:
    total = len(node.all_text())
    if not total:
        return 1.0
    link_text = sum(len(a.all_text()) for a in node.find_all({"a"}))
    return min(link_text / total, 1.0)


_CJK_KANA_RUN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3005\u30fc]+")
_NON_CJK_WORD_RE = re.compile(r"[^\s\u3000\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3005\u30fc]+")


def count_source_units(text: str, pair: LanguagePair | None = None) -> int:
    """Script-aware lexical unit counter for source prose.

    Uses ``pair.base.count_units(text)`` when a language pair is provided;
    otherwise counts spaced words plus 2-character CJK/Kana chunks so
    Japanese, Korean, and Chinese articles work even before a pair is bound.
    """
    source = text or ""
    if not source.strip():
        return 0
    if pair is not None:
        return pair.base.count_units(source)
    cjk_units = sum(max(1, (len(m.group(0)) + 1) // 2) for m in _CJK_KANA_RUN_RE.finditer(source))
    spaced_units = len(_NON_CJK_WORD_RE.findall(source))
    return cjk_units + spaced_units


def extract_article(html_text: str, *, pair: LanguagePair | None = None) -> dict[str, Any]:
    """Pull the title, byline and body paragraphs out of a page."""
    builder = _TreeBuilder()
    try:
        builder.feed(html_text)
    except Exception as exc:  # malformed markup is common and survivable
        raise FetchError(f"could not parse the page: {exc}") from None

    root = builder.root

    title = _page_title(root, html_text)
    byline = _find_byline(root)

    candidates: list[tuple[float, _Node]] = []
    for node in [root, *root.find_all({"article", "main", "section", "div", "td"})]:
        paragraphs = [p for p in node.find_all({"p"}) if len(p.all_text()) > 40]
        if len(paragraphs) < 2:
            continue
        score = float(sum(len(p.all_text()) for p in paragraphs))
        score += _POSITIVE.get(node.tag, 0)
        score *= 1.0 - _link_density(node)
        hint = node.classes
        if _POSITIVE_HINT.search(hint):
            score *= 1.35
        if _NEGATIVE_HINT.search(hint):
            score *= 0.25
        # Prefer the innermost container that still holds everything: a wrapper
        # around the whole page scores the same as the article inside it, and
        # picking the article keeps nav and footer out.
        score -= len(node.children) * 2
        candidates.append((score, node))

    if not candidates:
        raise FetchError("could not find any article text on that page")

    best = max(candidates, key=lambda pair: pair[0])[1]

    blocks: list[dict[str, str]] = []
    seen: set[str] = set()
    dropped_citations = 0
    for node in _walk_blocks(best):
        text = _clean_text(node.all_text())
        if len(text) < 25 or text in seen:
            continue
        if _link_density(node) > 0.55:  # a list of links, not prose
            continue
        if _looks_like_citation(text):
            dropped_citations += 1
            continue
        seen.add(text)
        kind = "h" if node.tag in {"h1", "h2", "h3", "h4"} else "p"
        if kind == "h" and len(text) > 120:
            kind = "p"
        blocks.append({"kind": kind, "text": text})

    # Drop headings that lead nothing.
    while blocks and blocks[0]["kind"] == "h":
        title = title or blocks[0]["text"]
        blocks.pop(0)
    while blocks and blocks[-1]["kind"] == "h":
        blocks.pop()

    paragraphs = [b for b in blocks if b["kind"] == "p"]
    words = sum(count_source_units(b["text"], pair=pair) for b in paragraphs)
    if words < 120:
        raise FetchError(
            f"only found {words} words of article text on that page -- it is probably "
            "paywalled, JavaScript-rendered, or not an article"
        )

    return {"title": title, "byline": byline, "blocks": blocks, "words": words,
            "dropped_citations": dropped_citations}


MIN_SOURCE_WORDS = 120


def split_paragraphs(text: str) -> list[str]:
    """The block structure of plain text, in one place.

    Blank lines separate blocks, which is the convention every word processor,
    mail client and CMS writes on copy. With no blank lines anywhere there is no
    other structure to find, so the newlines themselves become the boundaries --
    the alternative is treating a whole document as one paragraph, and a single
    enormous block is the one shape the weave cannot distribute Spanish across.

    Shared with the translation of the reader's own writing, which has to come
    back in the same shape it went in: if the two disagreed about what a paragraph
    is, a five-paragraph passage would be woven as one.
    """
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
) -> dict[str, Any]:
    """Read blocks out of text the reader pasted, rather than out of a page.

    For when the page cannot be fetched -- a paywall, a JavaScript-only reader, a
    host the app cannot reach -- but the reader can still read it themselves and
    copy it out. The paste stands in for the fetch, so everything downstream is
    the same pipeline rather than a reduced second path.

    The copy is not markup, so the structure has to be inferred from whitespace;
    see ``split_paragraphs``. Within a block, single newlines are joined back into
    one line, because most sources hard-wrap at a column and a paragraph broken
    every eighty characters would otherwise be woven as a dozen separate
    paragraphs.
    """
    chunks = split_paragraphs(text)

    blocks: list[dict[str, str]] = []
    title: str | None = None
    byline: str | None = None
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
        # The byline is tested before the headline, because "By Someone" is a
        # short line that does not end in punctuation and would otherwise be
        # taken for the title.
        if byline is None and not blocks and joined.lower().startswith("by ") and len(joined) < 90:
            byline = joined[3:].strip()
            continue
        # A pasted article normally arrives with its own headline on the first
        # line: short, and not a sentence. Taking it as the title keeps it out of
        # the weave, where it would otherwise be translated as a paragraph.
        if title is None and not blocks and len(lines) == 1 and _looks_like_headline(lines[0]):
            title = joined
            continue
        if joined:
            blocks.append({"kind": "p", "text": joined})

    # Headings that lead nothing, exactly as the page reader drops them: a first
    # heading is usually the article's own title, which is stored separately.
    while blocks and blocks[0]["kind"] == "h":
        title = title or blocks[0]["text"]
        blocks.pop(0)
    while blocks and blocks[-1]["kind"] == "h":
        blocks.pop()

    paragraphs = [b for b in blocks if b["kind"] == "p"]
    words = sum(count_source_units(b["text"], pair=pair) for b in paragraphs)
    if words < min_words:
        raise FetchError(
            f"only {words} words of text, and weaving a lesson needs at least {min_words} -- "
            "a headline or a summary is not enough to build one from"
        )

    return {"title": title, "byline": byline, "blocks": blocks, "words": words,
            "dropped_citations": 0}


def _looks_like_headline(line: str) -> bool:
    """Short, and not a sentence. A genuine one-line paragraph is rare in prose
    and ends in punctuation; a headline does not."""
    stripped = line.strip()
    return 3 < len(stripped) <= 120 and not stripped.endswith(
        (".", "!", "?", ":", ",", ";", "。", "！", "？")
    )


def _walk_blocks(node: _Node) -> Iterable[_Node]:
    """Yield block elements in document order, not descending into one block
    and out into another's territory (a <p> inside a <blockquote>, say)."""
    for child in node.children:
        if child.tag in _BLOCK_TAGS:
            yield child
        elif child.tag not in {"a", "span", "strong", "em", "b", "i", "code", "small"}:
            yield from _walk_blocks(child)


def _clean_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
    # Wikipedia-style footnote markers come through as "[ 1]" with a space;
    # the weave preserves them, so tidy them before they reach the page.
    text = re.sub(r"\[\s*(\d+)\s*\]", r"[\1]", text)
    return text.strip()


def _page_title(root: _Node, html_text: str) -> str | None:
    for meta in root.find_all({"meta"}):
        if meta.attrs.get("property") in ("og:title", "twitter:title"):
            content = meta.attrs.get("content")
            if content:
                return _clean_text(content)
    for node in root.find_all({"h1"}):
        text = _clean_text(node.all_text())
        if 8 < len(text) < 200:
            return text
    match = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.S | re.I)
    if match:
        title = _clean_text(match.group(1))
        return re.split(r"\s+[|—–-]\s+", title)[0].strip() or title
    return None


_BYLINE_RE = re.compile(r"^\s*(?:by|por|written by)\s+([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+){0,3})", re.I)

# A bibliography entry: "Bamford, J., Day, R. (2004). Extensive reading
# activities..." or "Smith, A. B. (1999)". Wikipedia's reference lists are
# ordinary <p> or <li> elements, so the extractor picks them up as prose and
# they end up mid-lesson -- untranslatable, unreadable, and enough to make a
# paragraph count as "0% Spanish" and wreck any measure of how evenly the weave
# is spread.
_CITATION_RE = re.compile(
    r"[A-Z][\w'’-]+,\s*(?:[A-Z]\.\s*){1,3}(?:et al\.?)?\s*[,(]?\s*(?:19|20)\d{2}"
)
# "Rott, Susanne; Williams, Jessica (2002)" -- full given names rather than
# initials. The trailing ; or ( is what keeps this off place names in ordinary
# prose ("Berkeley, California." does not match; "Berkeley, California;" would
# only appear in a list).
_FULLNAME_CITE_RE = re.compile(
    r"[A-Z][\w'’-]+,\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s*(?:[;(]|\d)"
)
_QUOTED_TITLE_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\),?\s*[\"“]")
_YEAR_PAREN_RE = re.compile(r"\((?:19|20)\d{2}[a-z]?\)")
# "1993, ELT J (1993) 47 (3): 250-267. doi: 10.1093/elt/47.3.250" -- a journal
# citation. The doi is decisive on its own.
_DOI_RE = re.compile(r"\bdoi:\s*10\.\d{4,}/|\bhttps?://doi\.org/")
_JOURNAL_RE = re.compile(r"\(\d{4}\)\s*\d+\s*\(\d+\)\s*:\s*\d+")


def _looks_like_citation(text: str) -> bool:
    """Bibliographies, reference lists and further-reading sections."""
    if len(text) > 700:
        return False                     # real prose can cite; a citation list cannot be long prose
    if _DOI_RE.search(text) or _JOURNAL_RE.search(text):
        return True
    citations = len(_CITATION_RE.findall(text)) + len(_FULLNAME_CITE_RE.findall(text))
    if citations >= 2:
        return True
    if citations == 1 and _QUOTED_TITLE_RE.search(text):
        return True
    if citations == 1 and len(_YEAR_PAREN_RE.findall(text)) >= 1 and len(text.split()) < 45:
        return True
    # "1 2 3 4 5 Author, A. (2001)..." -- a numbered reference run.
    if re.match(r"^\s*(?:\d{1,3}\s+){3,}", text):
        return True
    return False

# "By Jake Buehler September 21, 2026" otherwise yields an author called
# "Jake Buehler September" -- the date is capitalised too.
_DATE_WORDS = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday".split()
)


def _find_byline(root: _Node) -> str | None:
    for node in root.find_all({"meta"}):
        if node.attrs.get("name") in ("author", "article:author", "dc.creator"):
            content = node.attrs.get("content")
            if content:
                return _clean_text(content)
    for node in root.find_all({"p", "span", "div", "a", "address"}):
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
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _title_from_filename(filename: str) -> str:
    stem = Path(filename or "document").stem
    cleaned = re.sub(r"[_\-]+", " ", stem).strip()
    return cleaned or "Untitled"


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _safe_zip_path(name: str) -> str:
    raw = (name or "").replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("~") or _WIN_DRIVE_RE.match(raw):
        raise FetchError("EPUB contains an unsafe path")
    clean = posixpath.normpath(raw)
    if (
        clean in ("", ".", "..")
        or clean.startswith("../")
        or clean.startswith("/")
        or _WIN_DRIVE_RE.match(clean)
    ):
        raise FetchError("EPUB contains a path traversal entry")
    return clean


def _read_zip_member_bounded(
    zf: zipfile.ZipFile, member_name: str, remaining_budget: int
) -> bytes:
    if remaining_budget <= 0:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit")
    try:
        info = zf.getinfo(member_name)
    except KeyError as exc:
        raise FetchError(f"EPUB is missing expected entry: {member_name}") from exc
    if info.file_size > remaining_budget:
        raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit")
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > remaining_budget:
                raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit")
            chunks.append(chunk)
    return b"".join(chunks)


def _extract_epub_xhtml(
    xhtml_text: str, *, pair: LanguagePair | None = None
) -> tuple[str | None, str, int]:
    builder = _TreeBuilder()
    try:
        builder.feed(xhtml_text)
    except Exception as exc:
        raise FetchError(f"could not parse EPUB chapter markup: {exc}") from None

    root = builder.root
    body = next(root.find_all({"body"}), root)

    heading_title: str | None = None
    for htag in ("h1", "h2", "h3"):
        found = next(body.find_all({htag}), None)
        if found is not None:
            candidate = _clean_text(found.all_text())
            if candidate and len(candidate) <= 180:
                heading_title = candidate
                break
    if not heading_title:
        title_node = next(root.find_all({"title"}), None)
        if title_node is not None:
            candidate = _clean_text(title_node.all_text())
            if candidate and len(candidate) <= 180:
                heading_title = candidate

    parts: list[str] = []
    seen: set[str] = set()
    for node in _walk_blocks(body):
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
        raise FetchError("this file is not a valid EPUB archive") from None

    with zf:
        total_declared = 0
        member_lookup: dict[str, str] = {}
        for info in zf.infolist():
            clean_name = _safe_zip_path(info.filename)
            total_declared += max(0, int(info.file_size))
            if total_declared > MAX_EPUB_UNCOMPRESSED_BYTES:
                raise FetchError("EPUB exceeds the 20 MiB uncompressed size limit")
            member_lookup[clean_name] = info.filename
            member_lookup[clean_name.lower()] = info.filename

        budget = MAX_EPUB_UNCOMPRESSED_BYTES

        def read_entry(path: str) -> bytes:
            nonlocal budget
            clean = _safe_zip_path(path)
            actual = member_lookup.get(clean) or member_lookup.get(clean.lower())
            if actual is None:
                raise FetchError(f"EPUB is missing {clean}")
            data = _read_zip_member_bounded(zf, actual, budget)
            budget -= len(data)
            return data

        container_xml = read_entry("META-INF/container.xml")
        try:
            container_root = ET.fromstring(container_xml)
        except ET.ParseError:
            raise FetchError("EPUB META-INF/container.xml is malformed") from None

        opf_path = ""
        for elem in container_root.iter():
            if _local_tag(elem.tag) == "rootfile":
                opf_path = (elem.attrib.get("full-path") or "").strip()
                if opf_path:
                    break
        if not opf_path:
            raise FetchError("EPUB container.xml does not specify a package OPF file")
        opf_path = _safe_zip_path(urllib.parse.unquote(opf_path))
        opf_dir = posixpath.dirname(opf_path)

        opf_xml = read_entry(opf_path)
        try:
            opf_root = ET.fromstring(opf_xml)
        except ET.ParseError:
            raise FetchError("EPUB package OPF XML is malformed") from None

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
            raise FetchError("no readable chapters found in this EPUB")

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
        raise FetchError("the uploaded file is empty")
    if len(raw) > MAX_LOCAL_FILE_BYTES:
        raise FetchError(
            f"file is too large ({len(raw) // (1024 * 1024)} MiB; limit is {MAX_LOCAL_FILE_BYTES // (1024 * 1024)} MiB)"
        )

    ext = Path(filename or "").suffix.lower()
    if ext == ".epub":
        return _extract_epub(filename, raw, pair=pair)

    if ext in (".txt", ".md", ".markdown"):
        text = _decode_text_bytes(raw).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise FetchError("the file contains no readable text")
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

    raise FetchError("unsupported file type; choose a .epub, .txt, or .md file")
