"""Package packages/extension/ into dist/diglota-extension-<version>.zip.

Verifies shared asset sync (--check) before writing the archive.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from sync_extension_assets import EXT_DIR, ICON_SIZES, ROOT, SYNC_MAP, check_assets  # noqa: E402

DIST_DIR = ROOT / "dist"
IGNORED_NON_PACKAGED_NAMES = frozenset({".DS_Store", "Thumbs.db", "__pycache__"})
IGNORED_NON_PACKAGED_SUFFIXES = frozenset({".pyc", ".pyo", ".md"})
VALID_BROWSERS = ("chrome", "firefox")
UNSAFE_CSP_DIRECTIVES = ("unsafe-eval", "unsafe-inline")
VALIDATED_HTML_PAGES = ("popup.html", "options.html")

ALLOWED_ROOT_FILES = frozenset(
    {
        "manifest.json",
        "service-worker.js",
        "capture.js",
        "popup.html",
        "popup.js",
        "popup.css",
        "options.html",
        "options.js",
    }
)
ALLOWED_LIB_FILES = frozenset(
    {
        "lib/capture-bridge.js",
        "lib/contracts.js",
        "lib/import-pipeline.js",
        "lib/payload.js",
        "lib/popup-capture.js",
        "lib/popup-capture-request.js",
        "lib/popup-capture-view.js",
        "lib/popup-feedback.js",
        "lib/popup-jobs.js",
        "lib/popup-pair.js",
        "lib/popup-pair-helpers.js",
        "lib/popup-store.js",
        "lib/popup-submit.js",
        "lib/server.js",
        "lib/sw-context-menu.js",
        "lib/sw-jobs.js",
        "lib/sw-router.js",
    }
)
ALLOWED_ICON_FILES = frozenset(f"icons/icon-{size}.png" for size in ICON_SIZES)
ALLOWED_VENDOR_FILES = frozenset(dst.relative_to(EXT_DIR).as_posix() for _src, dst in SYNC_MAP)
ALLOWED_FILES = ALLOWED_ROOT_FILES | ALLOWED_LIB_FILES | ALLOWED_ICON_FILES | ALLOWED_VENDOR_FILES


def _is_ignored_non_packaged(path: Path) -> bool:
    if any(part in IGNORED_NON_PACKAGED_NAMES for part in path.parts):
        return True
    return path.suffix.lower() in IGNORED_NON_PACKAGED_SUFFIXES


def _collect_extension_files(ext_dir: Path) -> list[Path]:
    """Collect allowlisted extension files and fail on any unexpected file."""
    allowed: list[Path] = []
    unexpected: list[str] = []
    for path in sorted(ext_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ext_dir)
        if _is_ignored_non_packaged(rel):
            continue
        rel_posix = rel.as_posix()
        if rel_posix not in ALLOWED_FILES:
            unexpected.append(rel_posix)
            continue
        allowed.append(path)
    if unexpected:
        raise ValueError(
            "Unexpected unallowlisted file(s) in extension directory:\n  - "
            + "\n  - ".join(unexpected)
        )
    return allowed


class _HtmlAssetRefParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        t = tag.lower()
        if t == "script" and attr_map.get("src"):
            self.refs.append(("script", "src", attr_map["src"]))
        elif t == "link" and attr_map.get("href"):
            self.refs.append(("link", "href", attr_map["href"]))
        elif t == "img" and attr_map.get("src"):
            self.refs.append(("img", "src", attr_map["src"]))


def _is_external_ref(raw: str) -> bool:
    low = raw.lower()
    return low.startswith(
        ("http://", "https://", "data:", "blob:", "chrome-extension://", "moz-extension://", "//", "#")
    )


def _collect_html_asset_refs(html_path: Path, rel_html_posix: str) -> list[tuple[str, str]]:
    parser = _HtmlAssetRefParser()
    parser.feed(html_path.read_text(encoding="utf-8"))
    base_dir = posixpath.dirname(rel_html_posix)
    out: list[tuple[str, str]] = []
    for tag, attr, raw in parser.refs:
        if not raw or _is_external_ref(raw):
            continue
        cleaned = raw.split("#", 1)[0].split("?", 1)[0].strip()
        if not cleaned:
            continue
        joined = cleaned.lstrip("/") if cleaned.startswith("/") else (
            posixpath.join(base_dir, cleaned) if base_dir else cleaned
        )
        normalized = posixpath.normpath(joined).lstrip("./")
        out.append((f"{rel_html_posix} <{tag} {attr}>", normalized))
    return out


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


def _validate_manifest(
    manifest: dict[str, Any],
    staged_paths: set[str],
    ext_dir: Path | None = None,
) -> None:
    """Validate manifest asset paths, HTML asset references, and CSP before writing the extension zip."""
    errors: list[str] = []

    for field_name, rel_path in _collect_manifest_paths(manifest):
        if rel_path not in staged_paths:
            errors.append(f"manifest field {field_name!r} references missing asset {rel_path!r}")

    root_dir = ext_dir if ext_dir is not None else EXT_DIR
    for html_page in VALIDATED_HTML_PAGES:
        if html_page not in staged_paths:
            continue
        html_path = root_dir / html_page
        if not html_path.is_file():
            continue
        for ref_source, rel_target in _collect_html_asset_refs(html_path, html_page):
            if rel_target not in staged_paths:
                errors.append(f"{ref_source} references missing asset {rel_target!r}")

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


def _stage_and_validate(browser: str | None = None) -> tuple[dict[str, Any], str, list[Path]]:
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

    files = _collect_extension_files(EXT_DIR)
    staged_paths = {path.relative_to(EXT_DIR).as_posix() for path in files}
    _validate_manifest(effective_manifest, staged_paths, ext_dir=EXT_DIR)
    return effective_manifest, version, files


def build_extension_zip(output_dir: Path = DIST_DIR, browser: str | None = None) -> Path:
    effective_manifest, version, files = _stage_and_validate(browser=browser)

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
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate asset sync, allowlist, manifest, and HTML asset references without writing a zip.",
    )
    args = parser.parse_args(argv)
    targets: list[str | None] = list(VALID_BROWSERS) if args.browser == "all" else [args.browser]
    if args.check:
        check_targets: list[str | None] = list(VALID_BROWSERS) if args.browser in (None, "all") else [args.browser]
        for target in check_targets:
            _manifest, version, files = _stage_and_validate(browser=target)
            label = target or "universal"
            print(f"ok ({label}): version={version}, {len(files)} allowlisted files")
        return 0
    for target in targets:
        archive = build_extension_zip(browser=target)
        print(f"built {archive.relative_to(ROOT)} ({archive.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
