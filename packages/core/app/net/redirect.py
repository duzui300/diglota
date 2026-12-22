"""Shared redirect policy validation, urllib redirect handler, and opener factory."""

from __future__ import annotations

import http.cookiejar
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, cast

from .policy import (
    _BODY_DROP_STRIP_HEADERS,
    _CROSS_ORIGIN_STRIP_HEADERS,
    HttpPolicy,
    NetError,
    PinnedTargets,
    _get_default_ssl_context,
    _remaining_timeout,
    _strip_headers_case_insensitive,
)
from .security import (
    _PinnedHTTPHandler,
    _PinnedHTTPSHandler,
    _url_origin,
    validate_public_url,
)


@dataclass(frozen=True)
class RedirectDecision:
    """Validated redirect transition returned by :func:`validate_redirect`."""

    new_url: str
    clean_url: str
    cross_origin: bool
    preserve_method_and_body: bool
    hop_count: int


def normalize_redirect_location(current_url: str, location: str) -> str:
    """Validate and resolve a redirect ``Location`` header against ``current_url``."""
    if any(ch in location for ch in ("\r", "\n")):
        raise NetError(f"invalid redirect location: {location!r}", code="invalid_url")
    try:
        urlparts = urllib.parse.urlparse(location)
        if urlparts.scheme.lower() not in ("http", "https", ""):
            raise NetError(f"refusing redirect to unsupported scheme: {location!r}", code="invalid_url")
        if not urlparts.path and urlparts.netloc:
            urlparts = urlparts._replace(path="/")
        normalized = urllib.parse.urlunparse(urlparts)
        normalized = urllib.parse.quote(
            normalized,
            encoding="utf-8",
            safe=":/?#[]@!$&'()*+,;=%-._~",
        )
        return urllib.parse.urljoin(current_url, normalized)
    except NetError:
        raise
    except (ValueError, UnicodeError) as exc:
        raise NetError(f"invalid redirect location: {location!r}", code="invalid_url") from exc


def validate_redirect_target(
    *,
    current_url: str,
    new_url: str,
    method: str,
    status_code: int,
    policy: HttpPolicy,
    pinned_targets: PinnedTargets,
    hop_count: int,
    visited: dict[str, int],
    max_repeats: int = 4,
) -> RedirectDecision:
    """Enforce redirect security policy, DNS pinning, hop limit, and loop detection."""
    old_origin = _url_origin(current_url)
    new_origin = _url_origin(new_url)

    if (
        not policy.allow_https_downgrade
        and old_origin[0] == "https"
        and new_origin[0] == "http"
    ):
        raise NetError(
            "refusing HTTPS to HTTP downgrade redirect",
            code="https_downgrade",
            status_code=status_code,
        )

    if not policy.allow_private:
        resolve_dns = bool(not (policy.proxy or "").strip())
        validated = validate_public_url(new_url, resolve_dns=resolve_dns)
        if validated.addresses:
            pinned_targets[(validated.host, validated.port)] = validated.addresses

    method_upper = method.upper()
    if (
        policy.reject_post_body_drop_redirect
        and method_upper == "POST"
        and status_code in (301, 302, 303)
    ):
        raise NetError(
            f"refusing HTTP {status_code} redirect that would drop POST body",
            code="redirect_method_change",
            status_code=status_code,
        )

    next_hop = hop_count + 1
    if next_hop > policy.max_redirects:
        raise NetError(
            f"too many redirects (limit {policy.max_redirects})",
            code="too_many_redirects",
            status_code=status_code,
        )

    visited[new_url] = visited.get(new_url, 0) + 1
    if visited[new_url] >= max_repeats:
        raise NetError("redirect loop detected", code="too_many_redirects", status_code=status_code)

    return RedirectDecision(
        new_url=new_url,
        clean_url=new_url.replace(" ", "%20"),
        cross_origin=(old_origin != new_origin),
        preserve_method_and_body=(status_code in (307, 308)),
        hop_count=next_hop,
    )


def validate_redirect(
    *,
    current_url: str,
    location: str,
    method: str,
    status_code: int,
    policy: HttpPolicy,
    pinned_targets: PinnedTargets,
    hop_count: int,
    visited: dict[str, int],
    max_repeats: int = 4,
) -> RedirectDecision:
    """Normalize a redirect Location and enforce all redirect policy invariants."""
    new_url = normalize_redirect_location(current_url, location)
    return validate_redirect_target(
        current_url=current_url,
        new_url=new_url,
        method=method,
        status_code=status_code,
        policy=policy,
        pinned_targets=pinned_targets,
        hop_count=hop_count,
        visited=visited,
        max_repeats=max_repeats,
    )


def build_redirect_request(
    current_req: urllib.request.Request,
    decision: RedirectDecision,
    *,
    policy: HttpPolicy,
) -> urllib.request.Request:
    """Construct the next ``urllib.request.Request`` applying method/body and header-stripping rules."""
    method = current_req.get_method().upper()
    if decision.preserve_method_and_body:
        next_method = method
        next_data = current_req.data
        next_headers = dict(current_req.headers)
    else:
        next_method = "HEAD" if method == "HEAD" else "GET"
        next_data = None
        next_headers = {
            k: v
            for k, v in current_req.headers.items()
            if k.lower() not in _BODY_DROP_STRIP_HEADERS
        }

    new_req = urllib.request.Request(
        decision.clean_url,
        data=next_data,
        headers=next_headers,
        origin_req_host=current_req.origin_req_host,
        unverifiable=True,
        method=next_method,
    )
    if policy.strip_auth_on_cross_origin and decision.cross_origin:
        _strip_headers_case_insensitive(new_req.headers, _CROSS_ORIGIN_STRIP_HEADERS)
        _strip_headers_case_insensitive(new_req.unredirected_hdrs, _CROSS_ORIGIN_STRIP_HEADERS)
    return new_req


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(
        self,
        *,
        policy: HttpPolicy,
        pinned_targets: PinnedTargets,
        deadline: float | None = None,
    ) -> None:
        super().__init__()
        self._policy = policy
        self._pinned_targets = pinned_targets
        self._deadline = deadline
        self.__dict__["max_redirections"] = max(policy.max_redirects + 2, 10)

    def http_error_302(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any) -> Any:
        if "location" in headers:
            location = headers["location"]
        elif "uri" in headers:
            location = headers["uri"]
        else:
            return None

        newurl = normalize_redirect_location(req.full_url, location)
        visited = getattr(req, "redirect_dict", None)
        if visited is None:
            visited = {}
        hop_count = int(getattr(req, "_diglota_redirects", 0))

        decision = validate_redirect_target(
            current_url=req.full_url,
            new_url=newurl,
            method=req.get_method(),
            status_code=code,
            policy=self._policy,
            pinned_targets=self._pinned_targets,
            hop_count=hop_count,
            visited=visited,
            max_repeats=self.max_repeats,
        )

        new_req = self._build_urllib_redirect_request(req, fp, code, msg, headers, decision)
        if new_req is None:
            return None

        cast(Any, new_req)._diglota_redirects = decision.hop_count
        cast(Any, new_req).redirect_dict = visited

        # Close without draining an arbitrarily large redirect response body.
        try:
            fp.close()
        except Exception:
            pass

        next_timeout = _remaining_timeout(getattr(req, "timeout", self._policy.per_attempt_timeout), self._deadline)
        return self.parent.open(new_req, timeout=next_timeout)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def _build_urllib_redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        decision: RedirectDecision,
    ) -> urllib.request.Request | None:
        if decision.preserve_method_and_body:
            new_req: urllib.request.Request | None = build_redirect_request(req, decision, policy=self._policy)
        else:
            new_req = super().redirect_request(req, fp, code, msg, headers, decision.clean_url)
            if new_req is None:
                return None
            if self._policy.strip_auth_on_cross_origin and decision.cross_origin:
                _strip_headers_case_insensitive(new_req.headers, _CROSS_ORIGIN_STRIP_HEADERS)
                _strip_headers_case_insensitive(new_req.unredirected_hdrs, _CROSS_ORIGIN_STRIP_HEADERS)
        return new_req

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        visited: dict[str, int] = {}
        decision = validate_redirect_target(
            current_url=req.full_url,
            new_url=newurl,
            method=req.get_method(),
            status_code=code,
            policy=self._policy,
            pinned_targets=self._pinned_targets,
            hop_count=int(getattr(req, "_diglota_redirects", 0)),
            visited=visited,
            max_repeats=self.max_repeats,
        )
        return self._build_urllib_redirect_request(req, fp, code, msg, headers, decision)


def _build_opener(
    policy: HttpPolicy,
    *,
    pinned_targets: PinnedTargets,
    deadline: float | None = None,
) -> urllib.request.OpenerDirector:
    proxy = (policy.proxy or "").strip() or None
    use_pinning = (not policy.allow_private) and policy.pin_dns and (proxy is None)
    ssl_ctx = _get_default_ssl_context()

    handlers: list[Any] = [
        _SafeRedirectHandler(policy=policy, pinned_targets=pinned_targets, deadline=deadline)
    ]

    if proxy and not policy.allow_private:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))

    if use_pinning:
        handlers.append(_PinnedHTTPHandler(pinned_targets, deadline=deadline))
        handlers.append(_PinnedHTTPSHandler(pinned_targets, context=ssl_ctx, deadline=deadline))
    else:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_ctx))

    if policy.use_ephemeral_cookies:
        handlers.append(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    return urllib.request.build_opener(*handlers)


_DEFAULT_BUILD_OPENER = _build_opener
