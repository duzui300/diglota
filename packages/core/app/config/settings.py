"""Core ``Settings`` dataclass delegating persistence, panel validation, and endpoint resolution."""

from __future__ import annotations

import os
import sys
import urllib.parse
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from ..languages import DEFAULT_PAIR_ID
from ..logging_setup import refresh_redaction_secrets, register_secret_provider
from ..net.policy import redact_secret
from .endpoints import (
    LLMEndpoint,
    TTSEndpoint,
    build_role_settings,
    build_status_description,
    build_tts_settings,
    key_hint_for,
    resolve_llm,
    resolve_tts,
)
from .panel import PANEL_KEYS, origin_mismatch, prepare_panel_changes
from .paths import DEFAULT_CORPUS, DEFAULT_DATA, LEXICONS_DIR, load_env
from .persistence import read_saved_settings, update_saved_settings

_URL_KEY_PAIRS = (
    ("llm_base_url", "llm_api_key"), ("lookup_llm_base_url", "lookup_llm_api_key"),
    ("weave_llm_base_url", "weave_llm_api_key"), ("tts_base_url", "tts_api_key"),
)


def _parse_allowed_extension_ids(raw: str) -> tuple[str, ...]:
    return tuple(item.strip().lower() for item in (raw or "").split(",") if item.strip())


def _resolve_load_env() -> Any:
    pkg = sys.modules.get(__package__ or "")
    return getattr(pkg, "load_env", load_env) if pkg is not None else load_env


def _extract_proxy_secrets(proxy: str) -> tuple[str, ...]:
    raw = proxy.strip()
    if not raw:
        return ()
    parsed = urllib.parse.urlsplit(raw if "://" in raw else f"http://{raw}")
    userinfo = parsed.netloc.rsplit("@", 1)[0] if "@" in parsed.netloc else ""
    parts = [p for p in (raw, userinfo, urllib.parse.unquote(userinfo), parsed.password, urllib.parse.unquote(parsed.password or "")) if p]
    return tuple(dict.fromkeys(parts))


@dataclass
class Settings:
    corpus_dir: Path = field(default_factory=lambda: Path(os.environ.get("DIGLOT_CORPUS", DEFAULT_CORPUS)))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("DIGLOT_DATA", DEFAULT_DATA)))
    lexicons_dir: Path = field(default_factory=lambda: Path(os.environ.get("DIGLOT_LEXICONS", LEXICONS_DIR)))
    llm_base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL", "").rstrip("/"))
    # repr=False on all credential fields prevents tracebacks/logs from leaking them.
    llm_api_key: str = field(default_factory=lambda: os.environ.get("LLM_API_KEY", ""), repr=False)
    llm_model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL", ""))
    lookup_llm_base_url: str = field(default_factory=lambda: os.environ.get("LOOKUP_LLM_BASE_URL", "").rstrip("/"))
    lookup_llm_api_key: str = field(default_factory=lambda: os.environ.get("LOOKUP_LLM_API_KEY", ""), repr=False)
    lookup_llm_model: str = field(default_factory=lambda: os.environ.get("LOOKUP_LLM_MODEL", ""))
    weave_llm_base_url: str = field(default_factory=lambda: os.environ.get("WEAVE_LLM_BASE_URL", "").rstrip("/"))
    weave_llm_api_key: str = field(default_factory=lambda: os.environ.get("WEAVE_LLM_API_KEY", ""), repr=False)
    weave_llm_model: str = field(default_factory=lambda: os.environ.get("WEAVE_LLM_MODEL", ""))
    # Outbound web proxy (DIGLOT_PROXY); empty means connect directly.
    proxy: str = field(default_factory=lambda: os.environ.get("DIGLOT_PROXY", ""), repr=False)
    active_pair: str = field(default_factory=lambda: os.environ.get("DIGLOT_PAIR", DEFAULT_PAIR_ID).strip().lower() or DEFAULT_PAIR_ID)
    tts_provider: str = field(default_factory=lambda: (os.environ.get("TTS_PROVIDER", "browser").strip().lower() or "browser"))
    tts_base_url: str = field(default_factory=lambda: os.environ.get("TTS_BASE_URL", "").rstrip("/"))
    tts_api_key: str = field(default_factory=lambda: os.environ.get("TTS_API_KEY", ""), repr=False)
    tts_model: str = field(default_factory=lambda: os.environ.get("TTS_MODEL", ""))
    tts_voices: str = field(default_factory=lambda: os.environ.get("TTS_VOICES", ""))
    allowed_extension_ids: tuple[str, ...] = field(default_factory=lambda: _parse_allowed_extension_ids(os.environ.get("DIGLOT_ALLOWED_EXTENSION_IDS", "")))
    env_path: Path | None = None
    # Environment baseline kept so clearing a panel setting restores the env value.
    _env: dict[str, str] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._env = {key: getattr(self, key) for key in PANEL_KEYS}
        self.allowed_extension_ids = tuple(str(item).strip().lower() for item in self.allowed_extension_ids if str(item).strip())

    @classmethod
    def load(cls) -> Settings:
        env_path = _resolve_load_env()()
        settings = cls()
        settings.env_path = env_path
        settings.apply_saved()
        register_secret_provider(settings.secret_values)
        return settings

    @property
    def settings_file(self) -> Path:
        """Where the panel writes. Beside the database, not in the project."""
        return self.data_dir / "settings.json"

    def saved(self) -> dict[str, str]:
        """What the panel has set, ignoring anything else in the file."""
        return read_saved_settings(self.settings_file, PANEL_KEYS)

    @staticmethod
    def _origin_mismatch(old_url: str, new_url: str) -> bool:
        return origin_mismatch(old_url, new_url)

    def apply_saved(self) -> None:
        """Put the panel's values on top of the environment's."""
        for key in PANEL_KEYS:
            setattr(self, key, self._env.get(key, ""))
        saved = self.saved()
        for key, value in saved.items():
            setattr(self, key, value.rstrip("/") if key.endswith("_base_url") else value)
        for url_key, api_key in _URL_KEY_PAIRS:
            if url_key in saved and api_key not in saved:
                if self._origin_mismatch(self._env.get(url_key, ""), saved[url_key]):
                    setattr(self, api_key, "")
        refresh_redaction_secrets()

    def prepare_panel_changes(self, raw_changes: dict[str, Any]) -> dict[str, str]:
        """Validate URLs/providers and clear stale keys on origin changes for panel saves."""
        return prepare_panel_changes(self, raw_changes)

    def update_saved(self, changes: dict[str, str]) -> dict[str, str]:
        """Set or clear panel values, write ``settings.json`` atomically, and re-apply."""
        return update_saved_settings(self.settings_file, changes, PANEL_KEYS, on_saved=self.apply_saved)

    def key_hint(self, role: str = "default") -> str:
        """Enough of the key for the reader to recognise which one is set, never the secret."""
        return key_hint_for(self.llm_api_key if role == "default" else getattr(self, f"{role}_llm_api_key", ""))

    @property
    def llm_from(self) -> str | None:
        """Where the model settings came from, for the panel to say out loud."""
        if set(self.saved()) & {"llm_api_key", "llm_base_url", "llm_model"}:
            return "app"
        return "env" if (self.llm_api_key or self.llm_base_url or self.llm_model) else None

    def resolve_llm(self, role: str = "default") -> LLMEndpoint:
        return resolve_llm(self, role)

    def role_settings(self, role: str) -> dict[str, object]:
        return build_role_settings(self, role)

    @property
    def db_path(self) -> Path: return self.data_dir / "diglot.db"
    @property
    def server_file(self) -> Path: return self.data_dir / "server.json"
    @property
    def library_dir(self) -> Path: return self.data_dir / "library"
    @property
    def user_lexicons_dir(self) -> Path: return self.data_dir / "lexicons"
    @property
    def tts_cache_dir(self) -> Path: return self.data_dir / "tts_cache"

    @property
    def tts_from(self) -> str | None:
        if set(self.saved()) & {"tts_provider", "tts_base_url", "tts_api_key", "tts_model", "tts_voices"}:
            return "app"
        if self.tts_base_url or self.tts_api_key or self.tts_model or (self.tts_provider and self.tts_provider != "browser"):
            return "env"
        return None

    def resolve_tts(self) -> TTSEndpoint:
        return resolve_tts(self)

    def tts_settings(self) -> dict[str, object]:
        return build_tts_settings(self)

    @property
    def llm_ready(self) -> bool: return self.resolve_llm("default").ready
    @property
    def lookup_llm_ready(self) -> bool: return self.resolve_llm("lookup").ready
    @property
    def weave_llm_ready(self) -> bool: return self.resolve_llm("weave").ready

    def secret_values(self) -> tuple[str, ...]:
        """Return all non-empty public ``repr=False`` string secret values and proxy credentials."""
        secrets: list[str] = []
        for f in fields(self):
            if not f.repr and not f.name.startswith("_") and isinstance(val := getattr(self, f.name, ""), str) and val:
                secrets.extend(_extract_proxy_secrets(val) if f.name == "proxy" else (val,))
        return tuple(sorted(dict.fromkeys(secrets), key=len, reverse=True))

    def redact_secrets(self, text: str, *, default: str = "", max_len: int | None = None) -> str:
        """Redact all configured secret values from ``text``."""
        safe = str(text or default)
        limit = max(len(safe), 240) if max_len is None else max_len
        for secret in self.secret_values():
            safe = redact_secret(safe, secret, default=default, max_len=limit)
        return safe[:limit] if max_len is not None else safe

    def describe(self) -> dict[str, object]:
        return build_status_description(self)
