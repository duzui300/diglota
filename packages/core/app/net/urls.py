"""Shared stdlib-only HTTP(S) URL normalization, validation, and local-host helpers."""

from __future__ import annotations

import ipaddress
import urllib.parse

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_LOCAL_IPV4_NETWORKS = (
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_LOCAL_IPV6_NETWORKS = (
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("fc00::/7"),
)


def unwrap_ipv4_mapped(ip: IPAddress) -> IPAddress:
    """Unwrap IPv4-mapped IPv6 addresses (e.g. ``::ffff:127.0.0.1``) to IPv4."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_local_hostname(host: str, *, include_localhost_subdomains: bool = False) -> bool:
    """True for localhost/mDNS hostnames (and optionally ``*.localhost``)."""
    cleaned = (host or "").strip().lower().rstrip(".")
    if cleaned in ("localhost", "localhost.localdomain") or cleaned.endswith(".local"):
        return True
    return include_localhost_subdomains and cleaned.endswith(".localhost")


def is_local_ip(ip: IPAddress) -> bool:
    """True for loopback, RFC 1918, or IPv6 ULA addresses (excluding link-local/multicast/unspecified)."""
    unwrapped = unwrap_ipv4_mapped(ip)
    if unwrapped.is_link_local or unwrapped.is_unspecified or unwrapped.is_multicast:
        return False
    if isinstance(unwrapped, ipaddress.IPv4Address):
        if unwrapped.is_reserved:
            return False
        return any(unwrapped in net for net in _LOCAL_IPV4_NETWORKS)
    return any(unwrapped in net for net in _LOCAL_IPV6_NETWORKS)


def _extract_url_host(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        return ""
    return (parsed.hostname or "").strip().lower().rstrip(".")


def _parse_base_url(cleaned: str) -> urllib.parse.ParseResult:
    try:
        parsed = urllib.parse.urlparse(cleaned)
        _ = parsed.port
    except ValueError:
        raise ValueError(
            "Base URL must start with http:// or https:// and include a valid host and port."
        ) from None
    return parsed


def _has_query_or_fragment(parsed: urllib.parse.ParseResult, cleaned: str) -> bool:
    return bool(parsed.query or parsed.fragment or "?" in cleaned or "#" in cleaned)


def validate_base_url(url: str) -> str:
    """Validate that a configured base URL uses http(s) with a host and no query, fragment, or userinfo."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = _parse_base_url(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError("LLM base URL must start with http:// or https:// and include a host.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Base URL must not contain embedded credentials (username or password).")
    if _has_query_or_fragment(parsed, cleaned):
        raise ValueError("Base URL must not contain query strings or fragments.")
    return cleaned


def url_origin(url: str) -> tuple[str, str, int] | None:
    """Normalized ``(scheme, host, port)`` origin for an HTTP(S) endpoint URL."""
    cleaned = (url or "").strip()
    if not cleaned:
        return None
    try:
        parsed = urllib.parse.urlparse(cleaned)
        port = parsed.port
    except ValueError:
        return None
    scheme = (parsed.scheme or "").strip().lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if scheme not in ("http", "https") or not host:
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, effective_port)


def is_local_base_url(url: str) -> bool:
    """True for localhost / loopback / RFC 1918 or ULA LAN endpoints where API keys are optional."""
    host = _extract_url_host(url)
    if not host or "%" in host:
        return False
    if is_local_hostname(host):
        return True
    try:
        ip: IPAddress = ipaddress.ip_address(host)
    except ValueError:
        return False
    return is_local_ip(ip)
