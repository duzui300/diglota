"""Headless unit tests for non-GUI helpers in packages/win/setup_ui.py."""

from __future__ import annotations

import ast
import sys
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

WIN = Path(__file__).resolve().parents[1]
if str(WIN) not in sys.path:
    sys.path.insert(0, str(WIN))

import setup_ui as ui  # noqa: E402


def test_setup_ui_uses_only_stdlib() -> None:
    path = WIN / "setup_ui.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    non_stdlib = imported - sys.stdlib_module_names
    assert non_stdlib == set()


def test_set_dpi_awareness_and_dpi_scale(monkeypatch: pytest.MonkeyPatch) -> None:
    # Non-win32 returns 1.0 and no-ops
    monkeypatch.setattr(ui.sys, "platform", "linux")
    ui.set_dpi_awareness()
    assert ui.dpi_scale() == 1.0

    # Win32 with shcore.SetProcessDpiAwareness succeeding
    monkeypatch.setattr(ui.sys, "platform", "win32")
    called: list[str] = []
    windll = SimpleNamespace(
        shcore=SimpleNamespace(SetProcessDpiAwareness=lambda mode: called.append(f"shcore:{mode}")),
        user32=SimpleNamespace(
            SetProcessDPIAware=lambda: called.append("user32"),
            GetDpiForSystem=lambda: 144,
        ),
    )
    monkeypatch.setattr(ui.ctypes, "windll", windll, raising=False)
    ui.set_dpi_awareness()
    assert called == ["shcore:1"]
    assert ui.dpi_scale() == 1.5

    # Fallback to user32.SetProcessDPIAware when shcore raises OSError
    called.clear()
    windll.shcore = SimpleNamespace(
        SetProcessDpiAwareness=lambda _m: (_ for _ in ()).throw(OSError("unsupported"))
    )
    ui.set_dpi_awareness()
    assert called == ["user32"]

    # Out-of-range DPI or error falls back to 1.0
    windll.user32.GetDpiForSystem = lambda: 600
    assert ui.dpi_scale() == 1.0
    windll.user32.GetDpiForSystem = lambda: (_ for _ in ()).throw(OSError("no dpi"))
    assert ui.dpi_scale() == 1.0


def test_kit_themes_scaling_fonts_and_measure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ui, "dpi_scale", lambda: 1.5)

    kit_night = ui.Kit("night")
    assert kit_night.theme == "night"
    assert kit_night.colors == ui.PALETTES["night"]
    assert kit_night.px(10) == 15
    assert kit_night.font("serif", 20, "bold") == (ui.SERIF, -30, "bold")
    assert kit_night.font("sans", 14) == (ui.SANS, -21, "normal")
    assert kit_night.font("mono", 12) == (ui.MONO, -18, "normal")
    assert kit_night.font("Courier", 10) == ("Courier", -15, "normal")

    # Unknown theme falls back to paper
    kit_unknown = ui.Kit("neon")
    assert kit_unknown.theme == "paper"
    assert kit_unknown.colors == ui.PALETTES["paper"]

    # measure delegates to tkfont.Font
    monkeypatch.setattr(
        ui.tkfont,
        "Font",
        lambda font: SimpleNamespace(measure=lambda text: len(text) * 7),
    )
    assert kit_night.measure("abc", kit_night.font("mono", 12)) == 21


def test_fit_text_truncates_from_front_until_width_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ui, "dpi_scale", lambda: 1.0)
    kit = ui.Kit("paper")
    monkeypatch.setattr(kit, "measure", lambda text, _font: len(text) * 10)
    font = kit.font("mono", 12)

    assert ui.fit_text(kit, "short", font, 100) == "short"
    fitted = ui.fit_text(kit, r"C:\Users\Reader\Documents\Diglota", font, 100)
    assert fitted.startswith("…")
    assert len(fitted) * 10 <= 100
    assert fitted.endswith("Diglota")


def test_asset_resolution_checkout_and_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Checkout layout
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert ui.asset("diglota.ico") == WIN / "assets" / "diglota.ico"

    # Frozen layout: fallback when missing, _internal/assets, and root assets
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert ui.asset("diglota.ico") == tmp_path / "assets" / "diglota.ico"

    internal = tmp_path / "_internal" / "assets" / "diglota.ico"
    internal.parent.mkdir(parents=True)
    internal.write_bytes(b"ico")
    assert ui.asset("diglota.ico") == internal

    root_ico = tmp_path / "assets" / "diglota.ico"
    root_ico.parent.mkdir(parents=True)
    root_ico.write_bytes(b"ico")
    assert ui.asset("diglota.ico") == root_ico


def test_rounded_center_on_screen_and_apply_icon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # rounded clamps radius and calls create_polygon
    polygons: list[tuple[list[float], dict[str, Any]]] = []

    def fake_create_polygon(pts: list[float], **kw: Any) -> int:
        polygons.append((pts, kw))
        return 42

    fake_canvas = SimpleNamespace(create_polygon=fake_create_polygon)
    item_id = ui.rounded(fake_canvas, 0, 0, 100, 40, 50, fill="#fff")  # type: ignore[arg-type]
    assert item_id == 42
    assert len(polygons) == 1
    assert polygons[0][1]["smooth"] is True
    assert polygons[0][0][0] == 20.0  # radius clamped to height / 2

    # center_on_screen computes geometry slightly above center
    geom: list[str] = []
    fake_win = SimpleNamespace(
        update_idletasks=lambda: None,
        winfo_screenwidth=lambda: 1920,
        winfo_screenheight=lambda: 1080,
        geometry=lambda s: geom.append(s),
    )
    ui.center_on_screen(fake_win, 680, 470)  # type: ignore[arg-type]
    assert geom == ["680x470+620+287"]

    # apply_icon calls iconbitmap and swallows tk.TclError
    icons: list[str] = []
    win_ok = SimpleNamespace(iconbitmap=lambda default="": icons.append(default))
    ui.apply_icon(win_ok)  # type: ignore[arg-type]
    assert len(icons) == 1 and icons[0].endswith("diglota.ico")

    win_err = SimpleNamespace(
        iconbitmap=lambda **_kw: (_ for _ in ()).throw(tk.TclError("bad ico"))
    )
    ui.apply_icon(win_err)  # type: ignore[arg-type]
