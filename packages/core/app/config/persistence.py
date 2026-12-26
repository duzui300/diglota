"""Atomic owner-only ``0o600`` persistence helpers for ``data/settings.json``."""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("diglot")
_SETTINGS_LOCK = threading.Lock()


def _write_private_text(path: Path, text: str) -> None:
    """Create ``path`` exclusively with owner-only 0o600 permissions and write UTF-8 text."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        handle.write(text)


def read_saved_settings(settings_file: Path, panel_keys: tuple[str, ...]) -> dict[str, str]:
    """Read panel-owned non-empty string overrides from ``settings.json``."""
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        key: str(data[key]).strip()
        for key in panel_keys
        if isinstance(data.get(key), str) and str(data[key]).strip()
    }


def write_saved_settings(settings_file: Path, current: dict[str, str]) -> None:
    """Atomically write ``current`` with ``0o600`` permissions, or unlink when empty."""
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    if not current:
        settings_file.unlink(missing_ok=True)
        return
    payload = json.dumps(current, indent=2, sort_keys=True) + "\n"
    tmp = settings_file.with_name(
        f"{settings_file.name}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    )
    try:
        _write_private_text(tmp, payload)
        os.replace(tmp, settings_file)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def update_saved_settings(
    settings_file: Path,
    changes: dict[str, str],
    panel_keys: tuple[str, ...],
    *,
    on_saved: Callable[[], None] | None = None,
) -> dict[str, str]:
    """Merge panel changes under ``_SETTINGS_LOCK``, write atomically, and run ``on_saved``."""
    with _SETTINGS_LOCK:
        current = read_saved_settings(settings_file, panel_keys)
        for key, value in changes.items():
            if key not in panel_keys:
                continue
            text = str(value or "").strip()
            if text:
                current[key] = text
            else:
                current.pop(key, None)
        write_saved_settings(settings_file, current)
        if on_saved is not None:
            on_saved()
    log.info("settings written: %s", ", ".join(sorted(current)) or "(nothing)")
    return current
