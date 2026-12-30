"""Thread-safe registry of supported language profiles and language pairs."""

from __future__ import annotations

import threading
from typing import Any

from .builder import build_pair
from .pairs import BUILTIN_PAIRS, EN_ES_PAIR
from .profiles import BUILTIN_PROFILES
from .types import LanguagePair, LanguageProfile

DEFAULT_PAIR_ID = "en-es"
DEFAULT_PAIR = EN_ES_PAIR


class LanguageRegistry:
    """Stores :class:`LanguageProfile` and :class:`LanguagePair` definitions with alias resolution."""

    def __init__(
        self,
        initial: tuple[LanguagePair, ...] = BUILTIN_PAIRS,
        profiles: tuple[LanguageProfile, ...] = BUILTIN_PROFILES,
    ) -> None:
        self._lock = threading.RLock()
        self._pairs: dict[str, LanguagePair] = {}
        self._composed_pairs: dict[str, LanguagePair] = {}
        self._aliases: dict[str, str] = {}
        self._profiles: dict[str, LanguageProfile] = {}
        self._profile_aliases: dict[str, str] = {}
        self._version: int = 0
        for profile in profiles:
            self.register_profile(profile)
        for pair in initial:
            self.register(pair)

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def _normalize_profile_code(self, code: str) -> str:
        norm = (code or "").strip().lower()
        return self._profile_aliases.get(norm, norm)

    def register_profile(self, profile: LanguageProfile) -> None:
        with self._lock:
            canonical = profile.code.strip().lower()
            self._profiles[canonical] = profile
            self._version += 1
            if self._composed_pairs:
                self._composed_pairs = {
                    pair_key: pair
                    for pair_key, pair in self._composed_pairs.items()
                    if pair.base.code.strip().lower() != canonical
                    and pair.target.code.strip().lower() != canonical
                }
            for alias in profile.code_aliases:
                norm_alias = alias.strip().lower()
                if norm_alias and norm_alias != canonical:
                    self._profile_aliases[norm_alias] = canonical

    def get_profile(self, code: str) -> LanguageProfile:
        with self._lock:
            key = self._normalize_profile_code(code)
            if key in self._profiles:
                return self._profiles[key]
            raise KeyError(f"unsupported language profile: {code!r}")

    def list_profiles(self) -> list[LanguageProfile]:
        with self._lock:
            return list(self._profiles.values())

    def register(self, pair: LanguagePair) -> None:
        with self._lock:
            key = pair.id.strip().lower()
            self._pairs[key] = pair
            self._composed_pairs.pop(key, None)
            self.register_profile(pair.base)
            self.register_profile(pair.target)
            for alias in pair.aliases:
                norm = alias.strip().lower()
                if norm and norm != key:
                    self._aliases[norm] = key

    def create_pair(
        self,
        base_code: str,
        target_code: str,
        *,
        register: bool = True,
        **kwargs: Any,
    ) -> LanguagePair:
        """Assemble a new :class:`LanguagePair` from two registered profile codes in one call."""
        with self._lock:
            base = self.get_profile(base_code)
            target = self.get_profile(target_code)
            if base.code.strip().lower() == target.code.strip().lower():
                raise ValueError(
                    f"base and target language must differ (got {base.code!r})"
                )
            pair = build_pair(base, target, **kwargs)
            if register:
                self.register(pair)
            return pair

    def _resolve_key(self, pair_id: str | None) -> str:
        raw = (pair_id or "").strip().lower()
        if not raw:
            return DEFAULT_PAIR_ID
        if raw in self._pairs:
            return raw
        if raw in self._aliases:
            return self._aliases[raw]
        if "-" in raw:
            parts = raw.split("-")
            if len(parts) == 2:
                base_code = self._normalize_profile_code(parts[0])
                target_code = self._normalize_profile_code(parts[1])
                if base_code and target_code:
                    normalized = f"{base_code}-{target_code}"
                    if normalized in self._pairs:
                        return normalized
                    if normalized in self._aliases:
                        return self._aliases[normalized]
                    if base_code != target_code and base_code in self._profiles and target_code in self._profiles:
                        return normalized
        return raw

    def _parse_composable(self, key: str) -> tuple[str, str] | None:
        if not key or "-" not in key:
            return None
        parts = key.split("-")
        if len(parts) != 2:
            return None
        base_code = self._normalize_profile_code(parts[0])
        target_code = self._normalize_profile_code(parts[1])
        if not base_code or not target_code or base_code == target_code:
            return None
        if base_code in self._profiles and target_code in self._profiles:
            return base_code, target_code
        return None

    def canonical_pair_id(self, pair_id: str | None) -> str:
        """Return the canonical pair id for an id or alias (e.g. ``jp-kr`` -> ``ja-ko``)."""
        with self._lock:
            return self._resolve_key(pair_id)

    def has(self, pair_id: str | None) -> bool:
        if not pair_id:
            return False
        with self._lock:
            key = self._resolve_key(pair_id)
            return key in self._pairs or self._parse_composable(key) is not None

    def get(self, pair_id: str | None = None) -> LanguagePair:
        """Resolve ``pair_id`` (or an alias), composing lazily from registered profiles if needed."""
        with self._lock:
            key = self._resolve_key(pair_id)
            if key in self._pairs:
                return self._pairs[key]
            if key in self._composed_pairs:
                return self._composed_pairs[key]
            composable = self._parse_composable(key)
            if composable is not None:
                pair = self.create_pair(composable[0], composable[1], register=False)
                self._composed_pairs[key] = pair
                return pair
            raise KeyError(f"unsupported language pair: {pair_id!r}")

    def get_or_default(self, pair_id: str | None = None) -> LanguagePair:
        """Resolve ``pair_id`` (or an alias), composing lazily before falling back to :data:`DEFAULT_PAIR`."""
        if not pair_id:
            return DEFAULT_PAIR
        with self._lock:
            key = self._resolve_key(pair_id)
            if key in self._pairs:
                return self._pairs[key]
            if key in self._composed_pairs:
                return self._composed_pairs[key]
            composable = self._parse_composable(key)
            if composable is not None:
                pair = self.create_pair(composable[0], composable[1], register=False)
                self._composed_pairs[key] = pair
                return pair
            return DEFAULT_PAIR

    def list_pairs(self) -> list[LanguagePair]:
        with self._lock:
            return list(self._pairs.values())

    def resolve_language_name(self, target: str | None, *, default_pair: LanguagePair | None = None) -> str:
        """Resolve a language code or name (``en``, ``es``, ``ko``, ``日本語``) to its display name."""
        raw = (target or "").strip()
        pair = default_pair or DEFAULT_PAIR
        if not raw:
            return pair.target.name
        lowered = raw.lower()
        with self._lock:
            if lowered in self._profiles:
                return self._profiles[lowered].name
            for profile in self._profiles.values():
                if lowered == profile.name.lower() or lowered == profile.native_name.lower():
                    return profile.name
        if lowered.startswith(pair.base.code.lower()) and len(lowered) <= len(pair.base.name):
            if pair.base.name.lower().startswith(lowered):
                return pair.base.name
        return raw


_REGISTRY = LanguageRegistry()


def get_registry() -> LanguageRegistry:
    return _REGISTRY


def register_profile(profile: LanguageProfile) -> None:
    _REGISTRY.register_profile(profile)


def get_profile(code: str) -> LanguageProfile:
    return _REGISTRY.get_profile(code)


def list_profiles() -> list[LanguageProfile]:
    return _REGISTRY.list_profiles()


def register_pair(pair: LanguagePair) -> None:
    _REGISTRY.register(pair)


def create_pair(
    base_code: str,
    target_code: str,
    *,
    register: bool = True,
    **kwargs: Any,
) -> LanguagePair:
    return _REGISTRY.create_pair(base_code, target_code, register=register, **kwargs)


def canonical_pair_id(pair_id: str | None) -> str:
    return _REGISTRY.canonical_pair_id(pair_id)


def get_pair(pair_id: str | None = None) -> LanguagePair:
    return _REGISTRY.get(pair_id)


def get_pair_or_default(pair_id: str | None = None) -> LanguagePair:
    return _REGISTRY.get_or_default(pair_id)


def list_pairs() -> list[LanguagePair]:
    return _REGISTRY.list_pairs()


def resolve_language_name(target: str | None, *, default_pair: LanguagePair | None = None) -> str:
    return _REGISTRY.resolve_language_name(target, default_pair=default_pair)
