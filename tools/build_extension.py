"""Package packages/extension/ into dist/diglota-extension-<version>.zip.

Verifies shared asset sync (--check) before writing the archive.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from sync_extension_assets import EXT_DIR, ROOT, check_assets  # noqa: E402

DIST_DIR = ROOT / "dist"
EXCLUDED_NAMES = frozenset({".DS_Store", "Thumbs.db", "__pycache__", "README.md"})
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".md"})
VALID_BROWSERS = ("chrome", "firefox")
UNSAFE_CSP_DIRECTIVES = ("unsafe-eval", "unsafe-inline")


def _should_skip(path: Path) -> bool:
    if any(part in EXCLUDED_NAMES for part in path.parts):
        return True
    return path.suffix.lower() in EXCLUDED_SUFFIXES


def _manifest_for_browser(manifest: dict[str, Any], browser: str | None) -> dict[str, Any]:
    if not browser:
        return manifest
    copy: dict[str, Any] = json.loads(json.dumps(manifest))
    background = copy.get("background")
    if isinstance(background, dict):
        if browser == "chrome":
            background.pop("scripts", None)
        elif browser == "firefox":
            background.pop("service_worker", None)
    return copy


def _normalize_manifest_path(raw: str) -> str:
    return raw.strip().lstrip("/").removeprefix("./")


def _collect_manifest_paths(manifest: dict[str, Any]) -> list[tuple[str, str]]:
    """Collect ``(field_name, relative_posix_path)`` pairs referenced by manifest.json."""
    refs: list[tuple[str, str]] = []

    background = manifest.get("background")
    if isinstance(background, dict):
        sw = background.get("service_worker")
        if isinstance(sw, str) and sw.strip():
            refs.append(("background.service_worker", _normalize_manifest_path(sw)))
        scripts = background.get("scripts")
        if isinstance(scripts, list):
            for idx, item in enumerate(scripts):
                if isinstance(item, str) and item.strip():
                    refs.append((f"background.scripts[{idx}]", _normalize_manifest_path(item)))

    action = manifest.get("action")
    if isinstance(action, dict):
        popup = action.get("default_popup")
        if isinstance(popup, str) and popup.strip():
            refs.append(("action.default_popup", _normalize_manifest_path(popup)))
        default_icon = action.get("default_icon")
        if isinstance(default_icon, str) and default_icon.strip():
            refs.append(("action.default_icon", _normalize_manifest_path(default_icon)))
        elif isinstance(default_icon, dict):
            for size, icon_path in default_icon.items():
                if isinstance(icon_path, str) and icon_path.strip():
                    refs.append((f"action.default_icon.{size}", _normalize_manifest_path(icon_path)))

    icons = manifest.get("icons")
    if isinstance(icons, dict):
        for size, icon_path in icons.items():
            if isinstance(icon_path, str) and icon_path.strip():
                refs.append((f"icons.{size}", _normalize_manifest_path(icon_path)))

    options_ui = manifest.get("options_ui")
    if isinstance(options_ui, dict):
        page = options_ui.get("page")
        if isinstance(page, str) and page.strip():
            refs.append(("options_ui.page", _normalize_manifest_path(page)))

    options_page = manifest.get("options_page")
    if isinstance(options_page, str) and options_page.strip():
        refs.append(("options_page", _normalize_manifest_path(options_page)))

    side_panel = manifest.get("side_panel")
    if isinstance(side_panel, dict):
        default_path = side_panel.get("default_path")
        if isinstance(default_path, str) and default_path.strip():
            refs.append(("side_panel.default_path", _normalize_manifest_path(default_path)))

    devtools_page = manifest.get("devtools_page")
    if isinstance(devtools_page, str) and devtools_page.strip():
        refs.append(("devtools_page", _normalize_manifest_path(devtools_page)))

    content_scripts = manifest.get("content_scripts")
    if isinstance(content_scripts, list):
        for idx, entry in enumerate(content_scripts):
            if not isinstance(entry, dict):
                continue
            for key in ("js", "css"):
                items = entry.get(key)
                if isinstance(items, list):
                    for j, item in enumerate(items):
                        if isinstance(item, str) and item.strip():
                            refs.append((f"content_scripts[{idx}].{key}[{j}]", _normalize_manifest_path(item)))

    web_resources = manifest.get("web_accessible_resources")
    if isinstance(web_resources, list):
        for idx, entry in enumerate(web_resources):
            if isinstance(entry, dict):
                resources = entry.get("resources")
                if isinstance(resources, list):
                    for j, item in enumerate(resources):
                        if isinstance(item, str) and item.strip() and "*" not in item:
                            refs.append(
                                (f"web_accessible_resources[{idx}].resources[{j}]", _normalize_manifest_path(item))
                            )

    return refs


def _validate_manifest(manifest: dict[str, Any], staged_paths: set[str]) -> None:
    """Validate manifest asset paths and CSP before writing the extension zip."""
    errors: list[str] = []

    for field_name, rel_path in _collect_manifest_paths(manifest):
        if rel_path not in staged_paths:
            errors.append(f"manifest field {field_name!r} references missing asset {rel_path!r}")

    csp = manifest.get("content_security_policy")
    csp_entries: list[tuple[str, str]] = []
    if isinstance(csp, str):
        csp_entries.append(("content_security_policy", csp))
    elif isinstance(csp, dict):
        for key, value in csp.items():
            if isinstance(value, str):
                csp_entries.append((f"content_security_policy.{key}", value))

    for field_name, policy in csp_entries:
        lowered = policy.lower()
        for directive in UNSAFE_CSP_DIRECTIVES:
            if directive in lowered:
                errors.append(f"manifest field {field_name!r} contains forbidden CSP directive {directive!r}")

    if errors:
        raise ValueError("Invalid extension manifest:\n  - " + "\n  - ".join(errors))


def build_extension_zip(output_dir: Path = DIST_DIR, browser: str | None = None) -> Path:
    if browser is not None and browser not in VALID_BROWSERS:
        raise ValueError(f"Unsupported browser target: {browser!r} (expected one of {VALID_BROWSERS})")

    problems = check_assets()
    if problems:
        for item in problems:
            print(item, file=sys.stderr)
        raise SystemExit("extension assets are out of sync; run `python tools/sync_extension_assets.py` first")

    manifest_path = EXT_DIR / "manifest.json"
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    effective_manifest = _manifest_for_browser(manifest, browser)
    version = str(effective_manifest.get("version") or "0.0.0").strip()

    files = sorted(
        path for path in EXT_DIR.rglob("*")
        if path.is_file() and not _should_skip(path.relative_to(EXT_DIR))
    )
    staged_paths = {path.relative_to(EXT_DIR).as_posix() for path in files}
    _validate_manifest(effective_manifest, staged_paths)

    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"-{browser}" if browser else ""
    archive_path = output_dir / f"diglota-extension-{version}{suffix}.zip"

    rendered_manifest = (
        json.dumps(effective_manifest, indent=2) + "\n"
        if browser
        else None
    )
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            arcname = path.relative_to(EXT_DIR).as_posix()
            if arcname == "manifest.json" and rendered_manifest is not None:
                zf.writestr(arcname, rendered_manifest.encode("utf-8"))
            else:
                zf.write(path, arcname)

    return archive_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package the Diglota Clipper browser extension.")
    parser.add_argument(
        "--browser",
        choices=("chrome", "firefox", "all"),
        default=None,
        help="Optional browser-specific manifest target (default: universal archive).",
    )
    args = parser.parse_args(argv)
    targets: list[str | None] = list(VALID_BROWSERS) if args.browser == "all" else [args.browser]
    for target in targets:
        archive = build_extension_zip(browser=target)
        print(f"built {archive.relative_to(ROOT)} ({archive.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
