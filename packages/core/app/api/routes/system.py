"""System, status, language-pair metadata, settings, reset, and shutdown routes."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException

from ... import registers
from ...config import is_local_base_url, url_origin, validate_base_url
from ...languages import get_registry, list_pairs
from ...llm import LLMClient, LLMError
from ..deps import get_app
from ..schemas import SettingsBody, TestSettingsBody

log = logging.getLogger("diglot")
router = APIRouter()


@router.post("/api/quit")
def quit_app() -> dict[str, Any]:
    """Stop the server, because the reader asked it to."""
    from ... import server

    hook = server._shutdown
    if hook is None:
        raise HTTPException(
            501, "this app was started in a way that cannot be stopped from here"
        )
    threading.Timer(0.4, hook).start()
    return {"stopping": True}


@router.get("/api/status")
def status() -> dict[str, Any]:
    application = get_app()
    pair = application.active_pair
    pair_id = pair.id
    describe = application.settings.describe()
    describe["articles"] = len(application.library.all(pair_id=pair_id))
    describe["words"] = application.store.word_count(language_pair=pair_id)
    describe["due"] = application.store.due_count(language_pair=pair_id)
    describe["grading"] = application.grading.describe()
    describe["language"] = pair.to_dict()
    describe["active_pair"] = pair_id
    describe["languages"] = [p.to_dict() for p in list_pairs()]
    return describe


@router.get("/api/languages")
def language_pairs() -> dict[str, Any]:
    """Registered language pairs and the currently active pair."""
    application = get_app()
    return {
        "active": application.active_pair.id,
        "pairs": [pair.to_dict() for pair in list_pairs()],
    }


@router.get("/api/registers")
def register_options() -> dict[str, Any]:
    """The taxonomy, for the control that lets a reader correct a tag."""
    application = get_app()
    return {"registers": registers.options(pair=application.active_pair)}


@router.get("/api/settings")
def get_settings() -> dict[str, Any]:
    """What the app is configured with, and where each value came from."""
    application = get_app()
    settings = application.settings
    return {
        "active_pair": application.active_pair.id,
        "llm": settings.role_settings("default"),
        "lookup_llm": settings.role_settings("lookup"),
        "weave_llm": settings.role_settings("weave"),
        "warm_glosses": settings.warm_glosses or "off",
        "warm_glosses_active": settings.should_warm_glosses(),
        "judge": {
            "ready": settings.judge_ready,
            "model": settings.typesafe_model,
            "key_set": bool(settings.typesafe_api_key),
            "from": "app" if "typesafe_api_key" in settings.saved() else
                    ("env" if settings.typesafe_api_key else None),
        },
        "env_file": str(settings.env_path) if settings.env_path else None,
        "settings_file": str(settings.settings_file),
    }


@router.post("/api/settings")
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
    if "warm_glosses" in changes:
        mode = changes["warm_glosses"].strip().lower()
        if mode and mode not in ("off", "auto", "on"):
            raise HTTPException(400, "warm_glosses must be 'off', 'auto', or 'on'")
        changes["warm_glosses"] = mode
    if "active_pair" in changes:
        pair_id = changes["active_pair"].strip().lower()
        if pair_id and not get_registry().has(pair_id):
            supported = ", ".join(p.id for p in list_pairs())
            raise HTTPException(
                400, f"unknown language pair {pair_id!r} (supported: {supported})"
            )
        changes["active_pair"] = pair_id
    application.settings.update_saved(changes)
    application.reload_models()
    return get_settings()


def _sanitize_probe_error(detail: str, secret: str) -> str:
    cleaned = str(detail or "connection failed").strip()
    if secret and len(secret) >= 4:
        cleaned = cleaned.replace(secret, "***")
    return cleaned[:220]


@router.post("/api/settings/test")
def test_settings(body: TestSettingsBody) -> dict[str, Any]:
    """Send a tiny low-token probe to verify an LLM endpoint before saving."""
    application = get_app()
    endpoint = application.settings.resolve_llm(body.role)

    raw_url = (body.base_url or "").strip()
    if raw_url:
        try:
            base_url = validate_base_url(raw_url)
        except ValueError as exc:
            return {"ok": False, "latency_ms": 0, "model": "", "detail": str(exc)}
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
        return {"ok": False, "latency_ms": 0, "model": model, "detail": "Enter an API base URL first."}
    if not model:
        return {"ok": False, "latency_ms": 0, "model": "", "detail": "Enter a model name first."}
    if not api_key and not is_local_base_url(base_url):
        return {
            "ok": False,
            "latency_ms": 0,
            "model": model,
            "detail": "Enter an API key (keys are optional only for localhost endpoints).",
        }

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
        latency_ms = int((time.perf_counter() - started) * 1000)
        if exc.status_code == 401:
            detail = "Authentication failed (HTTP 401): check your API key."
        elif exc.status_code == 403:
            detail = "Access denied (HTTP 403): check key permissions or endpoint URL."
        elif exc.status_code == 404:
            detail = "Not found (HTTP 404): verify the base URL and model name."
        else:
            detail = _sanitize_probe_error(str(exc), api_key)
        return {"ok": False, "latency_ms": latency_ms, "model": model, "detail": detail}
    except Exception as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model": model,
            "detail": _sanitize_probe_error(f"{type(exc).__name__}: {exc}", api_key),
        }


@router.post("/api/reset")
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
