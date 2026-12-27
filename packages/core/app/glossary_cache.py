"""Compatibility shim re-exporting :mod:`app.glossary.cache`."""

from __future__ import annotations

from .glossary.cache import GlossaryCache, _GlossaryFlight, _PairCacheState

__all__ = ["GlossaryCache", "_GlossaryFlight", "_PairCacheState"]
