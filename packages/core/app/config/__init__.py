"""Configuration: where the corpus lives, where the database lives, and the keys.

Compatibility facade re-exporting all audited public symbols from the focused
submodules in ``app.config`` and shared URL helpers in ``app.net.urls``.
"""

from __future__ import annotations

from ..net.urls import is_local_base_url, url_origin, validate_base_url
from .endpoints import LLM_ROLES, LLMEndpoint, TTSEndpoint, key_hint_for
from .panel import PANEL_KEYS, TTS_PROVIDERS, parse_tts_voices, parse_tts_voices_by_provider
from .paths import (
    BUNDLE_ROOT,
    DEFAULT_CORPUS,
    DEFAULT_DATA,
    LEXICONS_DIR,
    PROJECT_ROOT,
    STATIC_DIR,
    UI_DIR,
    _env_candidates,
    _workspace_root,
    corpus_dir,
    load_env,
)
from .persistence import _SETTINGS_LOCK, _write_private_text
from .server_info import APP_VERSION, _client_url_host, remove_server_info, write_server_info
from .settings import Settings, _parse_allowed_extension_ids

__all__ = [
    "APP_VERSION",
    "BUNDLE_ROOT",
    "DEFAULT_CORPUS",
    "DEFAULT_DATA",
    "LEXICONS_DIR",
    "LLM_ROLES",
    "PANEL_KEYS",
    "PROJECT_ROOT",
    "STATIC_DIR",
    "TTS_PROVIDERS",
    "UI_DIR",
    "_SETTINGS_LOCK",
    "LLMEndpoint",
    "Settings",
    "TTSEndpoint",
    "_client_url_host",
    "_env_candidates",
    "_parse_allowed_extension_ids",
    "_workspace_root",
    "_write_private_text",
    "corpus_dir",
    "is_local_base_url",
    "key_hint_for",
    "load_env",
    "parse_tts_voices",
    "parse_tts_voices_by_provider",
    "remove_server_info",
    "url_origin",
    "validate_base_url",
    "write_server_info",
]
