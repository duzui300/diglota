"""Thread-safe multi-tier LLM and Tutor lifecycle registry."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from .config import Settings
from .languages import LanguagePair, get_pair_or_default
from .llm import LLMClient, LLMError
from .tutor import Tutor

log = logging.getLogger("diglot")


class ModelRegistry:
    """Owns the default, lookup, and weave LLM/Tutor tiers and thread-safe hot reloads."""

    def __init__(
        self,
        settings: Settings,
        *,
        get_active_pair: Callable[[], LanguagePair],
        resolve_pair: Callable[[LanguagePair | str | None], LanguagePair] | None = None,
    ) -> None:
        self._settings = settings
        self._get_active_pair = get_active_pair
        self._resolve_pair_fn = resolve_pair
        self._lock = threading.RLock()

        self._llm: LLMClient | None = None
        self._tutor: Tutor | None = None
        self._lookup_llm: LLMClient | None = None
        self._lookup_tutor: Tutor | None = None
        self._lookup_override: bool = False
        self._weave_llm: LLMClient | None = None
        self._weave_tutor: Tutor | None = None
        self._weave_override: bool = False
        self.rebuild()

    def _resolve_pair(self, pair: LanguagePair | str | None) -> LanguagePair:
        if self._resolve_pair_fn is not None:
            return self._resolve_pair_fn(pair)
        if pair is None:
            return self._get_active_pair()
        if isinstance(pair, LanguagePair):
            return pair
        if isinstance(pair, str) and pair.strip():
            return get_pair_or_default(pair.strip())
        return self._get_active_pair()

    @property
    def llm(self) -> LLMClient | None:
        with self._lock:
            return self._llm

    @llm.setter
    def llm(self, value: LLMClient | None) -> None:
        with self._lock:
            self._llm = value

    @property
    def tutor(self) -> Tutor | None:
        with self._lock:
            return self._tutor

    @tutor.setter
    def tutor(self, value: Tutor | None) -> None:
        with self._lock:
            self._tutor = value

    @property
    def lookup_tutor(self) -> Tutor | None:
        """Tutor used for word gloss lookups (falls back to default tutor unless overridden)."""
        with self._lock:
            if self._lookup_override:
                return self._lookup_tutor
            return self._tutor

    @property
    def weave_tutor(self) -> Tutor | None:
        """Tutor used for weaving passages into diglot lessons (falls back to default unless overridden)."""
        with self._lock:
            if self._weave_override:
                return self._weave_tutor
            return self._tutor

    def tutor_for_pair(
        self,
        pair: LanguagePair | str | None = None,
        *,
        role: str = "default",
    ) -> Tutor | None:
        """Return a Tutor bound to ``pair`` (defaulting to ``active_pair``)."""
        with self._lock:
            base_tutor = self.lookup_tutor if role == "lookup" else self.tutor
        if base_tutor is None:
            return None
        resolved = self._resolve_pair(pair)
        base_pair = getattr(base_tutor, "pair", None)
        if getattr(base_pair, "id", None) == resolved.id:
            return base_tutor
        if isinstance(base_tutor, Tutor):
            return Tutor(base_tutor.client, pair=resolved)
        return base_tutor

    def _build_client_for(self, role: str) -> tuple[LLMClient | None, Tutor | None, bool]:
        endpoint = self._settings.resolve_llm(role)
        override = role != "default" and not endpoint.inherited
        if role != "default" and not override:
            return None, None, False
        if not endpoint.ready:
            return None, None, override
        try:
            client = LLMClient(
                endpoint.base_url,
                endpoint.api_key,
                endpoint.model,
                proxy=self._settings.proxy or None,
            )
            return client, Tutor(client, pair=self._get_active_pair()), override
        except LLMError as exc:
            log.warning("LLM tier %s unavailable: %s", role, exc)
            return None, None, override

    def rebuild(self) -> None:
        """Build the AI tiers from the current settings (thread-safe)."""
        with self._lock:
            new_llm, new_tutor, _ = self._build_client_for("default")
            new_lookup_llm, new_lookup_tutor, new_lookup_override = self._build_client_for("lookup")
            new_weave_llm, new_weave_tutor, new_weave_override = self._build_client_for("weave")

            self._llm = new_llm
            self._tutor = new_tutor
            self._lookup_llm = new_lookup_llm
            self._lookup_tutor = new_lookup_tutor
            self._lookup_override = new_lookup_override
            self._weave_llm = new_weave_llm
            self._weave_tutor = new_weave_tutor
            self._weave_override = new_weave_override

    def reload(
        self,
        *,
        prev_pair: str | None = None,
        on_pair_change: Callable[[str, str], None] | None = None,
    ) -> str:
        """Re-read saved settings, notify on active-pair change, and rebuild all AI tiers."""
        before = prev_pair if prev_pair is not None else self._get_active_pair().id
        self._settings.apply_saved()
        new_pair = self._get_active_pair().id
        if on_pair_change is not None and new_pair != before:
            on_pair_change(before, new_pair)
        self.rebuild()
        log.info(
            "models rebuilt (pair=%s): default %s, lookup %s, weave %s",
            new_pair,
            "ready" if self.tutor else "not configured",
            "ready" if self.lookup_tutor else "not configured",
            "ready" if self.weave_tutor else "not configured",
        )
        return new_pair


__all__ = ["ModelRegistry"]
