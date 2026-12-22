"""HTTP fetching, URL normalization, error diagnosis, and HTML charset decoding."""

from __future__ import annotations

import codecs
import json
import re
import urllib.parse
from typing import Any

from .. import net
from ..languages import DEFAULT_PAIR, LanguagePair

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
