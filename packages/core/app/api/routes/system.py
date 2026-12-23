"""System, status, language-pair metadata, settings, reset, and shutdown routes."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException

from ...config import (
    TTS_PROVIDERS,
    is_local_base_url,
    parse_tts_voices,
    url_origin,
    validate_base_url,
)
from ...languages import get_registry, list_pairs, list_profiles
from ...llm import LLMClient, LLMError
from ..deps import get_app, get_shutdown_hook
from ..schemas import (
    LanguagesResponse,
    QuitResponse,
    ResetProgressResponse,
    SettingsBody,
    SettingsResponse,
    SettingsTestResponse,
    StatusResponse,
    TestSettingsBody,
)

log = logging.getLogger("diglot")
router = APIRouter()


@router.post("/api/quit", response_model=QuitResponse)
def quit_app() -> dict[str, Any]:
    """Stop the server, because the reader asked it to."""
    hook = get_shutdown_hook()
    if hook is None:
        raise HTTPException(
            501, "this app was started in a way that cannot be stopped from here"
        )
    threading.Timer(0.4, hook).start()
    return {"stopping": True}


@router.get("/api/status", response_model=StatusResponse)
def status() -> dict[str, Any]:
    application = get_app()
    pair = application.active_pair
    pair_id = pair.id
    describe = application.settings.describe()
    describe["app"] = "diglota"
    describe["version"] = "2.1.0"
    describe["mode"] = getattr(application, "runtime_mode", "web")
    describe["articles"] = len(application.library.all(pair_id=pair_id))
    describe["words"] = application.store.word_count(language_pair=pair_id)
    describe["due"] = application.store.due_count(language_pair=pair_id)
    describe["new_ready"] = application.store.new_ready_count(language_pair=pair_id)
    describe["language"] = pair.to_dict()
    describe["active_pair"] = pair_id
    describe["languages"] = [p.to_dict() for p in list_pairs()]
    describe["profiles"] = [p.to_dict() for p in list_profiles()]
    return describe


@router.get("/api/languages", response_model=LanguagesResponse)
def language_pairs() -> dict[str, Any]:
    """Registered language pairs, profiles, and the currently active pair."""
    application = get_app()
    return {
        "active": application.active_pair.id,
        "pairs": [pair.to_dict() for pair in list_pairs()],
        "profiles": [profile.to_dict() for profile in list_profiles()],
    }


@router.get("/api/settings", response_model=SettingsResponse)
def get_settings() -> dict[str, Any]:
    """What the app is configured with, and where each value came from."""
    application = get_app()
    settings = application.settings
    return {
        "active_pair": application.active_pair.id,
        "llm": settings.role_settings("default"),
        "lookup_llm": settings.role_settings("lookup"),
        "weave_llm": settings.role_settings("weave"),
        "tts": settings.tts_settings(),
        "env_file": str(settings.env_path) if settings.env_path else None,
        "settings_file": str(settings.settings_file),
    }


@router.post("/api/settings", response_model=SettingsResponse)
def save_settings(body: SettingsBody) -> dict[str, Any]:
    """Write the panel's values and put them to work immediately."""
    application = get_app()
    changes = {key: value for key, value in body.model_dump().items() if value is not None}
    for url_key, key_field, role in (
        ("llm_base_url", "llm_api_key", "default"),
        ("lookup_llm_base_url", "lookup_llm_api_key", "lookup"),
        ("weave_llm_base_url", "weave_llm_api_key", "weave"),
    ):
        if url_key in changes and changes[url_key].strip():
            try:
                changes[url_key] = validate_base_url(changes[url_key])
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            new_origin = url_origin(changes[url_key])
            active_url = (
                getattr(application.settings, url_key, "")
                or application.settings.resolve_llm(role).base_url
            )
            active_origin = url_origin(active_url)
            if new_origin and active_origin and new_origin != active_origin and key_field not in changes:
                changes[key_field] = ""
    if "tts_provider" in changes:
        provider = str(changes["tts_provider"] or "").strip().lower()
        if provider and provider not in TTS_PROVIDERS:
            raise HTTPException(
                400,
                f"unknown TTS provider {provider!r} (expected one of: {', '.join(TTS_PROVIDERS)})",
            )
        changes["tts_provider"] = provider
        if provider in ("browser", "browser_neural"):
            changes["tts_base_url"] = ""
            changes["tts_model"] = ""
    if "tts_base_url" in changes and str(changes["tts_base_url"]).strip():
        try:
            changes["tts_base_url"] = validate_base_url(str(changes["tts_base_url"]))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        new_origin = url_origin(changes["tts_base_url"])
        active_origin = url_origin(application.settings.resolve_tts().base_url)
        if new_origin and active_origin and new_origin != active_origin and "tts_api_key" not in changes:
            changes["tts_api_key"] = ""
    if "tts_voices" in changes:
        parsed_voices = parse_tts_voices(changes["tts_voices"])
        changes["tts_voices"] = json.dumps(parsed_voices, sort_keys=True) if parsed_voices else ""
    if "active_pair" in changes:
        pair_id = changes["active_pair"].strip().lower()
        registry = get_registry()
        if pair_id:
            parts = pair_id.split("-")
            if len(parts) == 2 and parts[0] and parts[0] == parts[1]:
                raise HTTPException(
                    400,
                    f"invalid language pair {pair_id!r}: base and target language must differ",
                )
            if not registry.has(pair_id):
                profiles = ", ".join(p.code for p in list_profiles())
                raise HTTPException(
                    400,
                    f"unknown language pair {pair_id!r} (available languages: {profiles})",
                )
            resolved = registry.get(pair_id)
            changes["active_pair"] = resolved.id
        else:
            changes["active_pair"] = ""
    application.settings.update_saved(changes)
    application.reload_models()
    return get_settings()


def _sanitize_probe_error(detail: str, secret: str) -> str:
    cleaned = str(detail or "connection failed").strip()
    if secret and len(secret) >= 4:
        cleaned = cleaned.replace(secret, "***")
    return cleaned[:220]


@router.post("/api/settings/test", response_model=SettingsTestResponse)
def test_settings(body: TestSettingsBody) -> dict[str, Any]:
    """Send a tiny low-token probe to verify an LLM endpoint before saving."""
    application = get_app()
    endpoint = application.settings.resolve_llm(body.role)

    raw_url = (body.base_url or "").strip()
    if raw_url:
        try:
            base_url = validate_base_url(raw_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    else:
        base_url = endpoint.base_url

    model = (body.model or "").strip() or endpoint.model
    raw_key = (body.api_key or "").strip()
    if raw_key:
        api_key = raw_key
    elif url_origin(base_url) and url_origin(base_url) == url_origin(endpoint.base_url):
        api_key = endpoint.api_key
    else:
        api_key = ""

    if not base_url:
        raise HTTPException(400, "Enter an API base URL first.")
    if not model:
        raise HTTPException(400, "Enter a model name first.")
    if not api_key and not is_local_base_url(base_url):
        raise HTTPException(
            400,
            "Enter an API key (keys are optional only for localhost endpoints).",
        )

    started = time.perf_counter()
    try:
        client = LLMClient(
            base_url,
            api_key,
            model,
            timeout=12,
            max_attempts=1,
            proxy=application.settings.proxy or None,
        )
        result = client.complete(
            "Reply with OK.",
            max_tokens=16,
            temperature=0.0,
            effort="none",
            timeout=12,
            attempts=1,
        )
        latency_ms = result.latency_ms or int((time.perf_counter() - started) * 1000)
        used_model = result.model or model
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "model": used_model,
            "detail": f"Connected in {latency_ms} ms",
        }
    except LLMError as exc:
        status_code = exc.status_code if exc.status_code in (400, 401, 403, 404, 429) else 502
        if exc.status_code == 401:
            detail = "Authentication failed (HTTP 401): check your API key."
        elif exc.status_code == 403:
            detail = "Access denied (HTTP 403): check key permissions or endpoint URL."
        elif exc.status_code == 404:
            detail = "Not found (HTTP 404): verify the base URL and model name."
        else:
            detail = _sanitize_probe_error(str(exc), api_key)
        raw_origin = url_origin(base_url)
        origin_str = f"{raw_origin[0]}://{raw_origin[1]}:{raw_origin[2]}" if raw_origin else "<unknown>"
        log_fn = log.error if status_code >= 500 else log.warning
        log_fn(
            "Settings LLM probe failed (role=%s origin=%s model=%s status=%d): %s",
            body.role,
            origin_str,
            model,
            status_code,
            detail,
        )
        raise HTTPException(status_code, detail) from None
    except Exception as exc:
        detail = _sanitize_probe_error(f"{type(exc).__name__}: {exc}", api_key)
        raw_origin = url_origin(base_url)
        origin_str = f"{raw_origin[0]}://{raw_origin[1]}:{raw_origin[2]}" if raw_origin else "<unknown>"
        log.error(
            "Settings LLM probe raised unexpected error (role=%s origin=%s model=%s): %s",
            body.role,
            origin_str,
            model,
            detail,
        )
        raise HTTPException(502, detail) from None


@router.post("/api/reset", response_model=ResetProgressResponse)
def reset_progress() -> dict[str, Any]:
    """Clear everything the reader has accumulated, keeping their lessons."""
    application = get_app()
    backup = application.store.backup(application.settings.data_dir / "backups")
    before = {
        "words": application.store.word_count(),
        "articles": len(application.library),
        "reviews": application.store.stats().get("reviews_total", 0),
    }
    application.store.reset()
    log.info("reset: cleared the reader's records (%s), backup at %s", before, backup)
    return {
        "cleared": before,
        "backup": str(backup),
        "kept": {
            "articles": len(application.library),
            "library": str(application.settings.library_dir),
        },
    }
