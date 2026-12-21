"""Package packages/extension/ into dist/diglota-extension-<version>.zip.

Verifies shared asset sync (--check) before writing the archive.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path
from typing import Optional

try:
    from tools.sync_extension_assets import EXT_DIR, ROOT, check_assets
except ImportError:
    from sync_extension_assets import EXT_DIR, ROOT, check_assets

DIST_DIR = ROOT / "dist"
EXCLUDED_NAMES = frozenset({".DS_Store", "Thumbs.db", "__pycache__"})
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo"})
VALID_BROWSERS = ("chrome", "firefox")


def _should_skip(path: Path) -> bool:
    if any(part in EXCLUDED_NAMES for part in path.parts):
        return True
    return path.suffix.lower() in EXCLUDED_SUFFIXES


def _manifest_for_browser(manifest: dict, browser: Optional[str]) -> dict:
    if not browser:
        return manifest
    copy = json.loads(json.dumps(manifest))
    background = copy.get("background")
    if isinstance(background, dict):
        if browser == "chrome":
            background.pop("scripts", None)
        elif browser == "firefox":
            background.pop("service_worker", None)
    return copy


def build_extension_zip(output_dir: Path = DIST_DIR, browser: Optional[str] = None) -> Path:
    if browser is not None and browser not in VALID_BROWSERS:
        raise ValueError(f"Unsupported browser target: {browser!r} (expected one of {VALID_BROWSERS})")

    problems = check_assets()
    if problems:
        for item in problems:
            print(item, file=sys.stderr)
        raise SystemExit("extension assets are out of sync; run `python tools/sync_extension_assets.py` first")

    manifest_path = EXT_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = str(manifest.get("version") or "0.0.0").strip()

    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"-{browser}" if browser else ""
    archive_path = output_dir / f"diglota-extension-{version}{suffix}.zip"

    files = sorted(
        path for path in EXT_DIR.rglob("*")
        if path.is_file() and not _should_skip(path.relative_to(EXT_DIR))
    )
    rendered_manifest = (
        json.dumps(_manifest_for_browser(manifest, browser), indent=2) + "\n"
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


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Package the Diglota Clipper browser extension.")
    parser.add_argument(
        "--browser",
        choices=("chrome", "firefox", "all"),
        default=None,
        help="Optional browser-specific manifest target (default: universal archive).",
    )
    args = parser.parse_args(argv)
    targets: list[Optional[str]] = list(VALID_BROWSERS) if args.browser == "all" else [args.browser]
    for target in targets:
        archive = build_extension_zip(browser=target)
        print(f"built {archive.relative_to(ROOT)} ({archive.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
