"""System, status, language-pair metadata, settings, reset, and shutdown routes."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException

from ...config import APP_VERSION
from ...languages import list_pairs, list_profiles
from ...llm import LLMClient, LLMError
from ..deps import get_app, get_shutdown_hook, validate_language_pair
from ..errors import map_upstream_status
from ..probes import format_origin, redact_probe_error, resolve_probe_credentials
from ..schemas.system import (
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
router = APIRouter(tags=["system"])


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


@router.get("/api/status", response_model=StatusResponse, response_model_exclude_unset=True)
def status() -> dict[str, Any]:
    application = get_app()
    pair = application.active_pair
    pair_id = pair.id
    describe = application.settings.describe()
    describe["app"] = "diglota"
    describe["version"] = APP_VERSION
    describe["mode"] = getattr(application, "runtime_mode", "web")
    describe["articles"] = len(application.library.all(pair_id=pair_id))
    describe["words"] = application.store.word_count(language_pair=pair_id)
    describe["due"] = application.store.due_count(language_pair=pair_id)
    describe["new_ready"] = application.store.new_ready_count(language_pair=pair_id)
    describe["language"] = pair.to_dict()
    describe["active_pair"] = pair_id
    profiles = list_profiles()
    describe["languages"] = [p.to_summary_dict() for p in list_pairs()]
    describe["profiles"] = [p.to_summary_dict() for p in profiles]
    starter_pairs = application.library.starter_pair_ids()
    describe["starter_pairs"] = starter_pairs
    if pair_id not in starter_pairs:
        active_presets = pair.base.starter_presets
        if active_presets:
            describe["starter_presets"] = {
                pair.base.code: [dict(item) for item in active_presets]
            }
        else:
            en_profile = next((p for p in profiles if p.code == "en" and p.starter_presets), None)
            if en_profile is not None:
                describe["starter_presets"] = {
                    "en": [dict(item) for item in en_profile.starter_presets]
                }
    return describe


@router.get("/api/languages", response_model=LanguagesResponse, response_model_exclude_unset=True)
def language_pairs() -> dict[str, Any]:
    """Registered language pairs, profiles, and the currently active pair."""
    application = get_app()
    profiles = list_profiles()
    return {
        "active": application.active_pair.id,
        "pairs": [pair.to_dict() for pair in list_pairs()],
        "profiles": [profile.to_dict() for profile in profiles],
        "starter_presets": {
            p.code: [dict(item) for item in p.starter_presets]
            for p in profiles
            if p.starter_presets
        },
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


def _normalize_active_pair_change(raw_pair: str) -> str:
    return validate_language_pair(raw_pair, allow_empty=True)


@router.post("/api/settings", response_model=SettingsResponse)
def save_settings(body: SettingsBody) -> dict[str, Any]:
    """Write the panel's values and put them to work immediately."""
    application = get_app()
    raw_changes = {key: value for key, value in body.model_dump().items() if value is not None}
    try:
        changes = application.settings.prepare_panel_changes(raw_changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if "active_pair" in changes:
        changes["active_pair"] = _normalize_active_pair_change(changes["active_pair"])
    application.settings.update_saved(changes)
    application.reload_models()
    return get_settings()


_LLM_PROBE_STATUS_MESSAGES: dict[int, str] = {
    401: "Authentication failed (HTTP 401): check your API key.",
    403: "Access denied (HTTP 403): check key permissions or endpoint URL.",
    404: "Not found (HTTP 404): verify the base URL and model name.",
}


@router.post("/api/settings/test", response_model=SettingsTestResponse)
def test_settings(body: TestSettingsBody) -> dict[str, Any]:
    """Send a tiny low-token probe to verify an LLM endpoint before saving."""
    application = get_app()
    endpoint = application.settings.resolve_llm(body.role)
    model = (body.model or "").strip() or endpoint.model
    base_url, api_key = resolve_probe_credentials(
        raw_url=body.base_url,
        raw_key=body.api_key,
        saved_base_url=endpoint.base_url,
        saved_api_key=endpoint.api_key,
        missing_url_detail="Enter an API base URL first.",
        missing_key_detail="Enter an API key (keys are optional only for localhost endpoints).",
    )
    if not model:
        raise HTTPException(400, "Enter a model name first.")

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
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "model": result.model or model,
            "detail": f"Connected in {latency_ms} ms",
        }
    except LLMError as exc:
        status_code = map_upstream_status(exc.status_code)
        detail = _LLM_PROBE_STATUS_MESSAGES.get(
            exc.status_code or 0,
            redact_probe_error(str(exc), api_key),
        )
        log_fn = log.error if status_code >= 500 else log.warning
        log_fn(
            "Settings LLM probe failed (role=%s origin=%s model=%s status=%d): %s",
            body.role,
            format_origin(base_url),
            model,
            status_code,
            detail,
        )
        raise HTTPException(status_code, detail) from None
    except Exception as exc:
        detail = redact_probe_error(f"{type(exc).__name__}: {exc}", api_key)
        log.error(
            "Settings LLM probe raised unexpected error (role=%s origin=%s model=%s): %s",
            body.role,
            format_origin(base_url),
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
        "words": application.store.word_count(language_pair=None),
        "articles": len(application.library),
        "reviews": application.store.review_count(language_pair=None),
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
