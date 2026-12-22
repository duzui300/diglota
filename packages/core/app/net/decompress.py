"""Bounded stream reading and Content-Encoding decompression."""

from __future__ import annotations

import gzip
import io
import time
import zlib
from collections.abc import Callable
from typing import Any

from .policy import (
    _DEFAULT_MAX_CONTENT_ENCODING_LAYERS,
    _READ_CHUNK_BYTES,
    NetError,
    _check_cancel_and_deadline,
    _net_package,
)

try:
    import brotli as _brotli
except ImportError:
    _brotli = None

try:
    from compression import zstd as _stdlib_zstd
except ImportError:
    _stdlib_zstd = None

try:
    import zstandard as _zstandard
except ImportError:
    _zstandard = None


def _get_codec(name: str, fallback: Any) -> Any:
    pkg = _net_package()
    if pkg is not None and hasattr(pkg, name):
        return getattr(pkg, name)
    return fallback


def supported_accept_encoding() -> str:
    """Return an Accept-Encoding header listing only encodings this process can decode."""
    tokens = ["gzip", "deflate"]
    if _get_codec("_brotli", _brotli) is not None:
        tokens.append("br")
    if _get_codec("_stdlib_zstd", _stdlib_zstd) is not None or _get_codec("_zstandard", _zstandard) is not None:
        tokens.append("zstd")
    return ", ".join(tokens)


def _set_stream_timeout(stream: Any, timeout: float) -> None:
    """Tighten the underlying socket timeout on an HTTP response stream when reachable."""
    cur = stream
    for _ in range(4):
        if cur is None:
            break
        setter = getattr(cur, "settimeout", None)
        if callable(setter):
            try:
                setter(timeout)
            except OSError:
                pass
            return
        raw = getattr(cur, "raw", None)
        sock = getattr(raw, "_sock", None) if raw is not None else getattr(cur, "_sock", None)
        if sock is not None and callable(getattr(sock, "settimeout", None)):
            try:
                sock.settimeout(timeout)
            except OSError:
                pass
            return
        nxt = getattr(cur, "fp", None)
        if nxt is cur:
            break
        cur = nxt


def read_bounded(
    stream: Any,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    read_fn = getattr(stream, "read1", None)
    if not callable(read_fn):
        read_fn = stream.read
    while True:
        if cancel_check is not None:
            cancel_check()
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NetError("request timed out", code="timeout", retryable=True)
            _set_stream_timeout(stream, remaining)
        try:
            chunk = read_fn(_READ_CHUNK_BYTES)
        except TypeError:
            chunk = read_fn()
            if not chunk:
                break
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            total += len(chunk)
            if total > limit:
                raise NetError("the page is too large to import", code="too_large") from None
            chunks.append(chunk)
            break
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        total += len(chunk)
        if total > limit:
            raise NetError("the page is too large to import", code="too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _decompress_zlib_bounded(
    raw: bytes,
    limit: int,
    wbits: int,
    *,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    decomp = zlib.decompressobj(wbits)
    out_parts: list[bytes] = []
    total = 0
    offset = 0
    view = memoryview(raw)
    while offset < len(view):
        _check_cancel_and_deadline(cancel_check, deadline)
        piece = view[offset : offset + _READ_CHUNK_BYTES]
        offset += len(piece)
        chunk = decomp.decompress(piece, limit - total + 1)
        total += len(chunk)
        if total > limit:
            raise NetError("the page is too large to import", code="too_large")
        if chunk:
            out_parts.append(chunk)
        while decomp.unconsumed_tail:
            _check_cancel_and_deadline(cancel_check, deadline)
            chunk = decomp.decompress(decomp.unconsumed_tail, limit - total + 1)
            total += len(chunk)
            if total > limit:
                raise NetError("the page is too large to import", code="too_large")
            if chunk:
                out_parts.append(chunk)
    _check_cancel_and_deadline(cancel_check, deadline)
    tail = decomp.flush()
    total += len(tail)
    if total > limit:
        raise NetError("the page is too large to import", code="too_large")
    if tail:
        out_parts.append(tail)
    if not decomp.eof:
        raise zlib.error("truncated deflate stream")
    return b"".join(out_parts)


def _read_bounded_preserving_cancel(
    stream: Any,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None,
    deadline: float | None,
) -> bytes:
    cancel_exc: list[BaseException] = []

    def wrapped_cancel() -> None:
        if cancel_check is None:
            return
        try:
            cancel_check()
        except BaseException as exc:
            cancel_exc.append(exc)
            raise

    try:
        return read_bounded(
            stream,
            limit,
            cancel_check=wrapped_cancel if cancel_check is not None else None,
            deadline=deadline,
        )
    except NetError:
        raise
    except Exception as exc:
        if cancel_exc and exc is cancel_exc[0]:
            raise
        raise NetError("could not decode compressed response", code="decode_error") from exc


def _decompress_brotli_bounded(
    raw: bytes,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None,
    deadline: float | None,
) -> bytes:
    brotli_mod = _get_codec("_brotli", _brotli)
    if brotli_mod is None:
        raise NetError("unsupported Content-Encoding: br", code="decode_error")
    try:
        decomp = brotli_mod.Decompressor()
    except Exception as exc:
        raise NetError("could not decode compressed response", code="decode_error") from exc
    out_parts: list[bytes] = []
    total = 0
    for offset in range(0, len(raw), _READ_CHUNK_BYTES):
        _check_cancel_and_deadline(cancel_check, deadline)
        try:
            chunk = decomp.process(
                raw[offset : offset + _READ_CHUNK_BYTES],
                output_buffer_limit=limit - total + 1,
            )
        except NetError:
            raise
        except Exception as exc:
            raise NetError("could not decode compressed response", code="decode_error") from exc
        total += len(chunk)
        if total > limit:
            raise NetError("the page is too large to import", code="too_large")
        if chunk:
            out_parts.append(chunk)
    if not decomp.is_finished():
        raise NetError("could not decode compressed response", code="decode_error")
    return b"".join(out_parts)


def _decompress_zstd_bounded(
    raw: bytes,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None,
    deadline: float | None,
) -> bytes:
    stdlib_zstd = _get_codec("_stdlib_zstd", _stdlib_zstd)
    if stdlib_zstd is not None:
        try:
            with stdlib_zstd.open(io.BytesIO(raw), "rb") as zs:
                return _read_bounded_preserving_cancel(
                    zs, limit, cancel_check=cancel_check, deadline=deadline
                )
        except NetError:
            raise
        except Exception as exc:
            if cancel_check is not None:
                cancel_check()
            raise NetError("could not decode compressed response", code="decode_error") from exc

    zstd_mod = _get_codec("_zstandard", _zstandard)
    if zstd_mod is not None:
        try:
            dctx = zstd_mod.ZstdDecompressor()
            with dctx.stream_reader(io.BytesIO(raw)) as reader:
                return _read_bounded_preserving_cancel(
                    reader, limit, cancel_check=cancel_check, deadline=deadline
                )
        except NetError:
            raise
        except Exception as exc:
            if cancel_check is not None:
                cancel_check()
            raise NetError("could not decode compressed response", code="decode_error") from exc

    raise NetError("unsupported Content-Encoding: zstd", code="decode_error")


def _decompress_single(
    raw: bytes,
    token: str,
    limit: int,
    *,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    _check_cancel_and_deadline(cancel_check, deadline)
    if token in ("", "identity"):
        return raw

    if token in ("gzip", "x-gzip"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                return read_bounded(gz, limit, cancel_check=cancel_check, deadline=deadline)
        except NetError:
            raise
        except (gzip.BadGzipFile, EOFError, OSError, zlib.error) as exc:
            raise NetError("could not decode compressed response", code="decode_error") from exc

    if token == "deflate":
        last_err: Exception | None = None
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return _decompress_zlib_bounded(
                    raw, limit, wbits, cancel_check=cancel_check, deadline=deadline
                )
            except NetError:
                raise
            except zlib.error as exc:
                last_err = exc
                continue
        raise NetError("could not decode compressed response", code="decode_error") from last_err

    if token == "br":
        return _decompress_brotli_bounded(raw, limit, cancel_check=cancel_check, deadline=deadline)

    if token == "zstd":
        return _decompress_zstd_bounded(raw, limit, cancel_check=cancel_check, deadline=deadline)

    raise NetError(f"unsupported Content-Encoding: {token}", code="decode_error")


def decompress_bounded(
    raw: bytes,
    encoding: str,
    limit: int,
    *,
    max_layers: int = _DEFAULT_MAX_CONTENT_ENCODING_LAYERS,
    cancel_check: Callable[[], None] | None = None,
    deadline: float | None = None,
) -> bytes:
    """Decode comma-separated Content-Encoding tokens in reverse application order."""
    _check_cancel_and_deadline(cancel_check, deadline)
    raw_encoding = encoding or ""
    if not raw_encoding.strip():
        return raw

    layer_limit = max(0, int(max_layers))
    max_total_tokens = max(layer_limit * 2, 8)
    if raw_encoding.count(",") >= max_total_tokens:
        raise NetError("too many Content-Encoding layers", code="decode_error")

    tokens = [tok.strip().lower() for tok in raw_encoding.split(",") if tok.strip()]
    if not tokens:
        return raw

    non_identity_count = sum(1 for tok in tokens if tok != "identity")
    if non_identity_count > layer_limit or len(tokens) > max_total_tokens:
        raise NetError("too many Content-Encoding layers", code="decode_error")

    data = raw
    for token in reversed(tokens):
        _check_cancel_and_deadline(cancel_check, deadline)
        data = _decompress_single(
            data, token, limit, cancel_check=cancel_check, deadline=deadline
        )
    return data
