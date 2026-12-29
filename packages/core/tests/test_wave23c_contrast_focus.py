"""Wave 23C regression tests: forced-colors cascade, shortcut states, and focus rings."""

from __future__ import annotations

import math
import os
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
COMPONENTS_CSS = ROOT / "packages" / "ui" / "static" / "components.css"
VENDOR_COMPONENTS_CSS = ROOT / "packages" / "extension" / "vendor" / "components.css"
STYLE_CSS = ROOT / "packages" / "ui" / "static" / "style.css"
POPUP_CSS = ROOT / "packages" / "extension" / "popup.css"
TOKENS_CSS = ROOT / "packages" / "ui" / "static" / "tokens.css"


def _oklch_to_linear_srgb(lightness: float, chroma: float, hue_deg: float) -> tuple[float, float, float]:
    """Convert OKLCH (L in 0..1, C >= 0, H in degrees) to linear sRGB."""
    h_rad = math.radians(hue_deg)
    a = chroma * math.cos(h_rad)
    b = chroma * math.sin(h_rad)

    l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_ = lightness - 0.0894841775 * a - 1.2914855480 * b

    l3 = l_ ** 3
    m3 = m_ ** 3
    s3 = s_ ** 3

    r = +4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3
    g = -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3
    bl = -0.0041960863 * l3 - 0.7034186147 * m3 + 1.7076147010 * s3
    return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, bl)))


def _relative_luminance(rgb_lin: tuple[float, float, float]) -> float:
    r, g, b = rgb_lin
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(c1: tuple[float, float, float], c2: tuple[float, float, float]) -> float:
    l1 = _relative_luminance(c1)
    l2 = _relative_luminance(c2)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _parse_oklch(value: str) -> tuple[float, float, float]:
    m = re.search(r"oklch\(\s*([\d.]+)%\s+([\d.]+)\s+([\d.]+)\s*\)", value)
    assert m, f"Expected oklch(...) value, got: {value!r}"
    return (float(m.group(1)) / 100.0, float(m.group(2)), float(m.group(3)))


def _find_chromium_executable() -> str | None:
    env_path = os.environ.get("CHROME_PATH")
    if env_path and Path(env_path).is_file():
        return env_path
    for name in ("google-chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def test_components_css_synced_and_forced_colors_chip_cascade() -> None:
    src = COMPONENTS_CSS.read_text(encoding="utf-8")
    vendor = VENDOR_COMPONENTS_CSS.read_text(encoding="utf-8")
    assert src == vendor, "packages/extension/vendor/components.css is out of sync"

    fc_idx = src.index("@media (forced-colors: active)")
    fc_block = src[fc_idx:]
    assert ".chips .choice.active" in fc_block
    assert ".choice.active *" in fc_block
    assert ".choice.active .choice-code" in fc_block
    assert ".choice.active .choice-name" in fc_block
    assert ".choice.active .muted" in fc_block
    assert "color: HighlightText;" in fc_block


def test_style_and_popup_forced_colors_and_focus_rules() -> None:
    style = STYLE_CSS.read_text(encoding="utf-8")
    popup = POPUP_CSS.read_text(encoding="utf-8")

    # Forced-colors in style.css
    style_fc = style[style.index("@media (forced-colors: active)") :]
    assert ".filter-row .choice.active" in style_fc
    assert ".filter-row .choice.active .muted" in style_fc
    assert ".legend-dot.seg-review" in style_fc
    assert ".settings-neural-progress-bar" in style_fc
    assert ".settings-neural-progress-fill" in style_fc

    # Pair switcher hover must not strip focus-visible outline in forced-colors mode
    pair_select_hover = re.search(r"\.pair-select:hover\s*\{[^}]*\}", style)
    assert pair_select_hover is not None
    assert "outline: none" not in pair_select_hover.group(0)

    pair_swap_hover = re.search(r"\.pair-swap:hover[^{]*\{[^}]*\}", style)
    assert pair_swap_hover is not None
    assert "outline: none" not in pair_swap_hover.group(0)

    # Pair switcher forced-colors disabled GrayText + busy focus-visible Highlight outline
    assert re.search(
        r"\.pair-select:disabled,\s*"
        r"\.pair-select\[aria-disabled=\"true\"\],\s*"
        r"\.pair-swap:disabled,\s*"
        r"\.pair-swap\[aria-disabled=\"true\"\]\s*\{[^}]*"
        r"background:\s*Canvas;[^}]*"
        r"color:\s*GrayText;[^}]*"
        r"border-color:\s*GrayText;[^}]*"
        r"opacity:\s*1;[^}]*"
        r"forced-color-adjust:\s*none;",
        style_fc,
    )
    assert re.search(
        r"\.pair-select\[aria-disabled=\"true\"\]:focus-visible,\s*"
        r"\.pair-swap\[aria-disabled=\"true\"\]:focus-visible\s*\{[^}]*"
        r"outline-color:\s*Highlight;",
        style_fc,
    )

    # Forced-colors in popup.css
    popup_fc = popup[popup.index("@media (forced-colors: active)") :]
    assert ".chips .choice.active" in popup_fc
    assert ".chips .choice.active .choice-code" in popup_fc
    assert ".chips .choice.active .choice-name" in popup_fc

    # Shortcuts modal: no opacity: .52 dimming on table
    assert not re.search(r"\.shortcuts-grid\.is-muted\s+\.shortcuts-table\s*\{\s*opacity:", style)
    assert ".shortcuts-grid.is-muted .shortcuts-table tr.is-single-key .kbd" in style
    assert "border-style: dashed;" in style

    # Focus-ring non-clipping on .grades and .read-player-inner
    grades_match = re.search(r"\.grades\s*\{[^}]*\}", style)
    assert grades_match is not None
    assert "overflow: hidden" not in grades_match.group(0)
    assert ".grades button:focus-visible { position: relative; z-index: 1; }" in style

    player_inner_match = re.search(r"\.read-player-inner\s*\{[^}]*\}", style)
    assert player_inner_match is not None
    assert "padding: 4px;" in player_inner_match.group(0)


def test_muted_shortcut_ink3_contrast_meets_wcag_aa_across_all_themes() -> None:
    tokens = TOKENS_CSS.read_text(encoding="utf-8")
    theme_blocks = {
        "paper": tokens.split(':root[data-theme="sepia"]')[0],
        "sepia": tokens.split(':root[data-theme="sepia"]')[1].split(':root[data-theme="night"]')[0],
        "night": tokens.split(':root[data-theme="night"]')[1],
    }

    for theme, block in theme_blocks.items():
        page_m = re.search(r"--page:\s*(oklch\([^)]+\))", block)
        ink3_m = re.search(r"--ink-3:\s*(oklch\([^)]+\))", block)
        assert page_m and ink3_m, f"Missing --page or --ink-3 in {theme}"
        page_rgb = _oklch_to_linear_srgb(*_parse_oklch(page_m.group(1)))
        ink3_rgb = _oklch_to_linear_srgb(*_parse_oklch(ink3_m.group(1)))
        ratio = _contrast_ratio(page_rgb, ink3_rgb)
        assert ratio >= 4.5, f"{theme} --ink-3 on --page contrast {ratio:.2f}:1 is below 4.5:1"


def test_browser_forced_colors_shortcuts_and_focus_rings() -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    chrome = _find_chromium_executable()
    if not chrome:
        pytest.skip("No Chromium/Chrome executable found")

    tokens_css = TOKENS_CSS.read_text(encoding="utf-8")
    components_css = COMPONENTS_CSS.read_text(encoding="utf-8")
    style_css = STYLE_CSS.read_text(encoding="utf-8")
    popup_css = POPUP_CSS.read_text(encoding="utf-8")

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=chrome,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            # 1. Forced-colors verification on web app primitives
            ctx_fc = browser.new_context(viewport={"width": 1280, "height": 800}, forced_colors="active")
            page = ctx_fc.new_page()
            page.set_content(
                f"""<!doctype html><html><head><style>
                {tokens_css}
                {components_css}
                {style_css}
                </style></head><body>
                <div class="chips">
                  <button class="choice active" id="web-chip">
                    <span class="choice-code" id="web-code">ES</span>
                    <span class="choice-name" id="web-name">Spanish</span>
                    <span class="muted" id="web-muted">12</span>
                  </button>
                </div>
                <div class="filter-row">
                  <button class="choice active" id="filter-chip">
                    All <span class="muted" id="filter-muted">(5)</span>
                  </button>
                </div>
                <span class="chart-legend">
                  <span class="legend-dot seg-read" id="dot-read"></span>
                  <span class="legend-dot seg-review" id="dot-review"></span>
                </span>
                <div class="settings-neural-progress-bar" id="neural-bar">
                  <div class="settings-neural-progress-fill" id="neural-fill" style="width:60%"></div>
                </div>
                <div class="pair-control" id="pair-active">
                  <select class="pair-select" id="pair-base"><option>English</option></select>
                  <button type="button" class="pair-swap" id="pair-swap">⇄</button>
                  <select class="pair-select" id="pair-target"><option>Spanish</option></select>
                </div>
                <div class="pair-control" id="pair-disabled">
                  <select class="pair-select" id="pair-base-dis" disabled><option>English</option></select>
                  <button type="button" class="pair-swap" id="pair-swap-dis" disabled>⇄</button>
                </div>
                <div class="pair-control" id="pair-busy">
                  <select class="pair-select" id="pair-base-busy" aria-disabled="true"><option>English</option></select>
                  <button type="button" class="pair-swap" id="pair-swap-busy" aria-disabled="true">⇄</button>
                </div>
                <button type="button" class="btn" id="ref-btn-dis" disabled>Disabled</button>
                </body></html>"""
            )
            fc_styles = page.evaluate(
                """() => {
                  const cs = (id) => getComputedStyle(document.getElementById(id));
                  return {
                    chipBg: cs('web-chip').backgroundColor,
                    chipFg: cs('web-chip').color,
                    codeFg: cs('web-code').color,
                    nameFg: cs('web-name').color,
                    mutedFg: cs('web-muted').color,
                    filterBg: cs('filter-chip').backgroundColor,
                    filterFg: cs('filter-chip').color,
                    filterMutedFg: cs('filter-muted').color,
                    dotReadBg: cs('dot-read').backgroundColor,
                    dotReviewBg: cs('dot-review').backgroundColor,
                    neuralBarBg: cs('neural-bar').backgroundColor,
                    neuralBarBorder: cs('neural-bar').borderTopWidth,
                    neuralFillBg: cs('neural-fill').backgroundColor,
                    refDisFg: cs('ref-btn-dis').color,
                    refDisBg: cs('ref-btn-dis').backgroundColor,
                    pairBaseDisFg: cs('pair-base-dis').color,
                    pairBaseDisBg: cs('pair-base-dis').backgroundColor,
                    pairBaseDisOpacity: cs('pair-base-dis').opacity,
                    pairSwapDisFg: cs('pair-swap-dis').color,
                    pairSwapDisBg: cs('pair-swap-dis').backgroundColor,
                    pairSwapDisOpacity: cs('pair-swap-dis').opacity,
                    pairBaseBusyFg: cs('pair-base-busy').color,
                    pairBaseBusyOpacity: cs('pair-base-busy').opacity,
                    pairSwapBusyFg: cs('pair-swap-busy').color,
                    pairSwapBusyOpacity: cs('pair-swap-busy').opacity,
                  };
                }"""
            )
            assert fc_styles["codeFg"] == fc_styles["chipFg"]
            assert fc_styles["nameFg"] == fc_styles["chipFg"]
            assert fc_styles["mutedFg"] == fc_styles["chipFg"]
            assert fc_styles["filterBg"] == fc_styles["chipBg"]
            assert fc_styles["filterFg"] == fc_styles["chipFg"]
            assert fc_styles["filterMutedFg"] == fc_styles["chipFg"]
            assert fc_styles["dotReadBg"] == fc_styles["chipBg"]
            assert fc_styles["dotReadBg"] != fc_styles["dotReviewBg"]
            assert fc_styles["neuralBarBorder"] == "1px"
            assert fc_styles["neuralFillBg"] == fc_styles["chipBg"]
            assert fc_styles["neuralBarBg"] != fc_styles["neuralFillBg"]

            # Forced-colors disabled and aria-disabled pair switcher controls use GrayText and opacity 1
            assert fc_styles["pairBaseDisFg"] == fc_styles["refDisFg"]
            assert fc_styles["pairBaseDisBg"] == fc_styles["refDisBg"]
            assert fc_styles["pairBaseDisOpacity"] == "1"
            assert fc_styles["pairSwapDisFg"] == fc_styles["refDisFg"]
            assert fc_styles["pairSwapDisBg"] == fc_styles["refDisBg"]
            assert fc_styles["pairSwapDisOpacity"] == "1"
            assert fc_styles["pairBaseBusyFg"] == fc_styles["refDisFg"]
            assert fc_styles["pairBaseBusyOpacity"] == "1"
            assert fc_styles["pairSwapBusyFg"] == fc_styles["refDisFg"]
            assert fc_styles["pairSwapBusyOpacity"] == "1"

            # Keyboard focus + hover on .pair-select and .pair-swap must retain 2px solid outline
            page.locator("#filter-chip").focus()
            page.keyboard.press("Tab")
            assert page.evaluate("() => document.activeElement.id") == "pair-base"
            page.locator("#pair-base").hover()
            base_focus_hover = page.evaluate(
                """() => {
                  const cs = getComputedStyle(document.getElementById('pair-base'));
                  return { style: cs.outlineStyle, width: cs.outlineWidth };
                }"""
            )
            assert base_focus_hover["style"] == "solid"
            assert base_focus_hover["width"] == "2px"

            page.keyboard.press("Tab")
            assert page.evaluate("() => document.activeElement.id") == "pair-swap"
            page.locator("#pair-swap").hover()
            swap_focus_hover = page.evaluate(
                """() => {
                  const cs = getComputedStyle(document.getElementById('pair-swap'));
                  return { style: cs.outlineStyle, width: cs.outlineWidth };
                }"""
            )
            assert swap_focus_hover["style"] == "solid"
            assert swap_focus_hover["width"] == "2px"

            # Keyboard focus on aria-disabled="true" controls must show Highlight outline
            page.keyboard.press("Tab")  # #pair-target
            page.keyboard.press("Tab")  # #pair-base-busy
            assert page.evaluate("() => document.activeElement.id") == "pair-base-busy"
            busy_base_focus = page.evaluate(
                """() => {
                  const cs = getComputedStyle(document.getElementById('pair-base-busy'));
                  return { style: cs.outlineStyle, width: cs.outlineWidth, color: cs.outlineColor };
                }"""
            )
            assert busy_base_focus["style"] == "solid"
            assert busy_base_focus["width"] == "2px"
            assert busy_base_focus["color"] == fc_styles["chipBg"]

            page.keyboard.press("Tab")  # #pair-swap-busy
            assert page.evaluate("() => document.activeElement.id") == "pair-swap-busy"
            busy_swap_focus = page.evaluate(
                """() => {
                  const cs = getComputedStyle(document.getElementById('pair-swap-busy'));
                  return { style: cs.outlineStyle, width: cs.outlineWidth, color: cs.outlineColor };
                }"""
            )
            assert busy_swap_focus["style"] == "solid"
            assert busy_swap_focus["width"] == "2px"
            assert busy_swap_focus["color"] == fc_styles["chipBg"]

            # 2. Forced-colors verification on extension popup chips
            ext_page = ctx_fc.new_page()
            ext_page.set_content(
                f"""<!doctype html><html><head><style>
                {tokens_css}
                {components_css}
                {popup_css}
                </style></head><body>
                <div class="chips">
                  <button class="choice active" id="ext-chip">
                    <span class="choice-code" id="ext-code">EN-ES</span>
                    <span class="choice-name" id="ext-name">English -> Spanish</span>
                  </button>
                </div>
                </body></html>"""
            )
            ext_styles = ext_page.evaluate(
                """() => {
                  const cs = (id) => getComputedStyle(document.getElementById(id));
                  return {
                    chipBg: cs('ext-chip').backgroundColor,
                    chipFg: cs('ext-chip').color,
                    codeFg: cs('ext-code').color,
                    nameFg: cs('ext-name').color,
                  };
                }"""
            )
            assert ext_styles["codeFg"] == ext_styles["chipFg"]
            assert ext_styles["nameFg"] == ext_styles["chipFg"]
            assert ext_styles["chipBg"] == fc_styles["chipBg"]
            ctx_fc.close()

            # 3. Standard mode: shortcuts states + focus ring non-clipping
            ctx_std = browser.new_context(viewport={"width": 1280, "height": 800})
            std_page = ctx_std.new_page()
            std_page.set_content(
                f"""<!doctype html><html><head><style>
                {tokens_css}
                {components_css}
                {style_css}
                </style></head><body>
                <div class="shortcuts-grid is-muted" id="shortcuts-grid">
                  <table class="shortcuts-table" id="shortcuts-table">
                    <tbody>
                      <tr id="row-active">
                        <td class="shortcuts-keys"><kbd class="kbd" id="kbd-active">Ctrl</kbd></td>
                        <td>Open quick switcher</td>
                      </tr>
                      <tr class="is-single-key" id="row-single">
                        <td class="shortcuts-keys"><kbd class="kbd" id="kbd-single">?</kbd></td>
                        <td>Show shortcuts <span class="shortcut-status" id="status-single">Off</span></td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div class="grades" id="grades">
                  <button type="button" id="g1"><span class="label">Again</span></button>
                  <button type="button" id="g2"><span class="label">Hard</span></button>
                  <button type="button" id="g3"><span class="label">Good</span></button>
                  <button type="button" id="g4"><span class="label">Easy</span></button>
                </div>
                <div class="read-player" id="read-player">
                  <div class="read-player-inner" id="read-player-inner">
                    <button type="button" class="btn ghost xs" id="p-prev">Previous</button>
                    <button type="button" class="btn primary xs" id="p-toggle">Pause</button>
                    <span class="spacer"></span>
                    <button type="button" class="btn ghost xs" id="p-stop">Close</button>
                  </div>
                </div>
                </body></html>"""
            )
            std_metrics = std_page.evaluate(
                """() => {
                  const cs = (id) => getComputedStyle(document.getElementById(id));
                  const inner = document.getElementById('read-player-inner').getBoundingClientRect();
                  const prev = document.getElementById('p-prev').getBoundingClientRect();
                  const stop = document.getElementById('p-stop').getBoundingClientRect();
                  return {
                    tableOpacity: cs('shortcuts-table').opacity,
                    kbdActiveBorder: cs('kbd-active').borderTopStyle,
                    kbdSingleBorder: cs('kbd-single').borderTopStyle,
                    statusDisplay: cs('status-single').display,
                    gradesOverflow: cs('grades').overflow,
                    g1Radius: cs('g1').borderTopLeftRadius,
                    g4Radius: cs('g4').borderTopRightRadius,
                    playerPadTop: cs('read-player-inner').paddingTop,
                    playerPadLeft: cs('read-player-inner').paddingLeft,
                    prevTopGap: prev.top - inner.top,
                    prevBottomGap: inner.bottom - prev.bottom,
                    prevLeftGap: prev.left - inner.left,
                    stopRightGap: inner.right - stop.right,
                  };
                }"""
            )
            assert std_metrics["tableOpacity"] == "1"
            assert std_metrics["kbdActiveBorder"] == "solid"
            assert std_metrics["kbdSingleBorder"] == "dashed"
            assert std_metrics["statusDisplay"] == "inline-block"
            assert std_metrics["gradesOverflow"] == "visible"
            assert std_metrics["g1Radius"] == "3px"
            assert std_metrics["g4Radius"] == "3px"
            assert std_metrics["playerPadTop"] == "4px"
            assert std_metrics["playerPadLeft"] == "4px"
            assert std_metrics["prevTopGap"] >= 3.5
            assert std_metrics["prevBottomGap"] >= 3.5
            assert std_metrics["prevLeftGap"] >= 3.5
            assert std_metrics["stopRightGap"] >= 3.5

            # Narrow 2x2 breakpoint check for .grades
            std_page.set_viewport_size({"width": 480, "height": 800})
            narrow = std_page.evaluate(
                """() => {
                  const cs = (id) => getComputedStyle(document.getElementById(id));
                  return {
                    g1TL: cs('g1').borderTopLeftRadius,
                    g1BL: cs('g1').borderBottomLeftRadius,
                    g2TR: cs('g2').borderTopRightRadius,
                    g3BL: cs('g3').borderBottomLeftRadius,
                    g4BR: cs('g4').borderBottomRightRadius,
                  };
                }"""
            )
            assert narrow["g1TL"] == "3px"
            assert narrow["g1BL"] == "0px"
            assert narrow["g2TR"] == "3px"
            assert narrow["g3BL"] == "3px"
            assert narrow["g4BR"] == "3px"
            ctx_std.close()
        finally:
            browser.close()
