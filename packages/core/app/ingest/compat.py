"""Signature-aware compatibility invocation helper for monkeypatched callables and stubs."""

from __future__ import annotations

import inspect
import sys
from collections.abc import Callable
from typing import Any


def _seam(name: str, fallback: Any) -> Any:
    """Resolve a monkeypatchable callable from the ``app.ingest`` facade module."""
    pkg = sys.modules.get(__package__ or "")
    if pkg is not None and hasattr(pkg, name):
        return getattr(pkg, name)
    return fallback


def call_compat(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke ``fn(*args, **filtered_kwargs)``, dropping keyword arguments unsupported by ``fn``.

    Unlike nested ``except TypeError:`` fallback blocks, this inspects ``fn``'s signature
    before calling it so genuine ``TypeError`` bugs raised inside ``fn`` are never swallowed.
    """
    if not kwargs:
        return fn(*args)
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)

    params = sig.parameters
    if any(param.kind is inspect.Parameter.VAR_KEYWORD for param in params.values()):
        return fn(*args, **kwargs)

    accepted = {
        name
        for name, param in params.items()
        if param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    filtered = {k: v for k, v in kwargs.items() if k in accepted}
    return fn(*args, **filtered)
