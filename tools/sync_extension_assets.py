"""Sync canonical shared UI assets and brand icons into packages/extension/.

Usage:
    python tools/sync_extension_assets.py          # copy & generate assets
    python tools/sync_extension_assets.py --check  # exit 1 if any target is missing or drifted
"""

from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_STATIC = ROOT / "packages" / "ui" / "static"
EXT_DIR = ROOT / "packages" / "extension"
VENDOR_DIR = EXT_DIR / "vendor"
ICONS_DIR = EXT_DIR / "icons"
WIN_ICO = ROOT / "packages" / "win" / "assets" / "diglota.ico"
WIN_MARK = ROOT / "packages" / "win" / "assets" / "diglota-mark.png"

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ICON_SIZES = (16, 32, 48, 128)
TEAL = (31, 74, 62)
ICON_CANVAS = 1024
ICON_RADIUS = 0.22
ICON_MARK_WIDTH = 0.84

SYNC_MAP: tuple[tuple[Path, Path], ...] = (
    (UI_STATIC / "tokens.css", VENDOR_DIR / "tokens.css"),
    (UI_STATIC / "components.css", VENDOR_DIR / "components.css"),
    (UI_STATIC / "js" / "lib" / "dom.js", VENDOR_DIR / "dom.js"),
    (UI_STATIC / "js" / "lib" / "diag.js", VENDOR_DIR / "diag.js"),
    (UI_STATIC / "js" / "lib" / "api.js", VENDOR_DIR / "api.js"),
    (UI_STATIC / "js" / "lib" / "weave-controls.js", VENDOR_DIR / "weave-controls.js"),
    (UI_STATIC / "js" / "lib" / "job-card.js", VENDOR_DIR / "job-card.js"),
    (UI_STATIC / "brand" / "diglota-mark.svg", VENDOR_DIR / "brand" / "diglota-mark.svg"),
    (UI_STATIC / "brand" / "diglota-mark-night.svg", VENDOR_DIR / "brand" / "diglota-mark-night.svg"),
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _extract_ico_pngs(ico_path: Path) -> dict[int, bytes]:
    if not ico_path.is_file():
        return {}
    raw = ico_path.read_bytes()
    if len(raw) < 6:
        return {}
    reserved, typ, count = struct.unpack_from("<HHH", raw, 0)
    if reserved != 0 or typ != 1:
        return {}
    frames: dict[int, bytes] = {}
    for index in range(count):
        entry_offset = 6 + index * 16
        if entry_offset + 16 > len(raw):
            break
        w, h, _colors, _res, _planes, _bpp, size, offset = struct.unpack_from("<BBBBHHII", raw, entry_offset)
        width = w or 256
        height = h or 256
        chunk = raw[offset : offset + size]
        if width == height and chunk.startswith(PNG_SIGNATURE):
            frames[width] = chunk
    return frames


def _render_icons_with_pillow(sizes: tuple[int, ...]) -> dict[int, bytes]:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return {}
    if not WIN_MARK.is_file():
        return {}
    mark = Image.open(WIN_MARK).convert("RGBA")
    canvas = Image.new("RGBA", (ICON_CANVAS, ICON_CANVAS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(
        (0, 0, ICON_CANVAS - 1, ICON_CANVAS - 1),
        radius=int(ICON_CANVAS * ICON_RADIUS),
        fill=TEAL,
    )
    width = int(ICON_CANVAS * ICON_MARK_WIDTH)
    height = round(mark.height * width / mark.width)
    mark = mark.resize((width, height), Image.LANCZOS)
    canvas.alpha_composite(mark, ((ICON_CANVAS - width) // 2, (ICON_CANVAS - height) // 2))
    out: dict[int, bytes] = {}
    for size in sizes:
        buf = io.BytesIO()
        canvas.resize((size, size), Image.LANCZOS).save(buf, format="PNG", optimize=True)
        out[size] = buf.getvalue()
    return out


def expected_icon_bytes() -> dict[int, bytes]:
    frames = _extract_ico_pngs(WIN_ICO)
    missing = tuple(size for size in ICON_SIZES if size not in frames)
    if missing:
        frames.update(_render_icons_with_pillow(missing))
    return {size: frames[size] for size in ICON_SIZES if size in frames}


def check_assets() -> list[str]:
    problems: list[str] = []
    for src, dst in SYNC_MAP:
        rel_src = src.relative_to(ROOT).as_posix()
        rel_dst = dst.relative_to(ROOT).as_posix()
        if not src.is_file():
            problems.append(f"MISSING SOURCE: {rel_src}")
            continue
        if not dst.is_file():
            problems.append(f"MISSING TARGET: {rel_dst} (from {rel_src})")
            continue
        if _sha256_file(src) != _sha256_file(dst):
            problems.append(f"DRIFTED: {rel_dst} != {rel_src}")

    icons = expected_icon_bytes()
    for size in ICON_SIZES:
        icon_path = ICONS_DIR / f"icon-{size}.png"
        rel_icon = icon_path.relative_to(ROOT).as_posix()
        if not icon_path.is_file():
            problems.append(f"MISSING ICON: {rel_icon}")
            continue
        actual = icon_path.read_bytes()
        if not actual.startswith(PNG_SIGNATURE):
            problems.append(f"INVALID PNG: {rel_icon}")
            continue
        if size in icons and _sha256_bytes(actual) != _sha256_bytes(icons[size]):
            problems.append(f"DRIFTED ICON: {rel_icon}")

    return problems


def sync_assets() -> int:
    for src, dst in SYNC_MAP:
        if not src.is_file():
            print(f"error: missing source file {src.relative_to(ROOT)}", file=sys.stderr)
            return 1
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)

    icons = expected_icon_bytes()
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    for size in ICON_SIZES:
        icon_path = ICONS_DIR / f"icon-{size}.png"
        if size in icons:
            icon_path.write_bytes(icons[size])
        elif not icon_path.is_file():
            print(
                f"error: cannot generate {icon_path.relative_to(ROOT)} (install Pillow or keep packages/win/assets/diglota.ico)",
                file=sys.stderr,
            )
            return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync shared UI modules and icons to packages/extension/.")
    parser.add_argument("--check", action="store_true", help="Fail if any synced asset is missing or drifted.")
    args = parser.parse_args(argv)

    if args.check:
        problems = check_assets()
        if problems:
            for item in problems:
                print(item, file=sys.stderr)
            return 1
        print(f"ok: {len(SYNC_MAP)} vendor files and {len(ICON_SIZES)} icons are in sync")
        return 0

    code = sync_assets()
    if code == 0:
        print(f"synced {len(SYNC_MAP)} vendor files and {len(ICON_SIZES)} icons into {EXT_DIR.relative_to(ROOT)}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
