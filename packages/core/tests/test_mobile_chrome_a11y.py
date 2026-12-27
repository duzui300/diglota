"""Playwright accessibility & mobile ergonomics tests for responsive toolbars and compact read-aloud player.

Covers:
1. WCAG 2.2 SC 1.4.10 Reflow (320x256 zero horizontal overflow, 0px persistent chrome)
2. WCAG 2.2 SC 2.4.11 Focus Not Obscured (0 obscured forward/backward Tab targets in ja-ko Reader)
3. WCAG 2.2 Techniques C34 & C43 (unsticking wrapped toolbars + static bar 0px scroll-padding)
4. Compact single-row <= 48px #read-player on <= 620px viewports with Options popover & shortcuts
5. Desktop (1280x800) sticky/fixed chrome preservation
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/status", timeout=2) as res:
                if res.status == 200:
                    return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError(f"Server at {base_url} did not become ready within {timeout}s")


def _measure_persistent_chrome(page) -> dict:
    return page.evaluate("""() => {
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const bars = [
            { id: 'topbar', el: document.querySelector('.topbar') },
            { id: 'reader-bar', el: document.getElementById('reader-bar') },
            { id: 'read-player', el: document.getElementById('read-player') },
        ];
        let persistentH = 0;
        const details = {};
        for (const { id, el } of bars) {
            if (!el || el.hidden) {
                details[id] = { visible: false, position: el ? getComputedStyle(el).position : null, height: 0 };
                continue;
            }
            const style = getComputedStyle(el);
            const visible = style.display !== 'none' && style.visibility !== 'hidden';
            const h = visible ? Math.round(el.getBoundingClientRect().height) : 0;
            const persistent = visible && (style.position === 'fixed' || style.position === 'sticky');
            if (persistent) persistentH += h;
            details[id] = { visible, position: style.position, height: h, persistent };
        }
        const rootStyle = getComputedStyle(document.documentElement);
        return {
            vw,
            vh,
            persistentH,
            persistentPct: vh > 0 ? (persistentH / vh) * 100 : 0,
            overflow: document.documentElement.scrollWidth > vw,
            scrollW: document.documentElement.scrollWidth,
            scrollPadTop: parseFloat(rootStyle.scrollPaddingTop) || 0,
            scrollPadBottom: parseFloat(rootStyle.scrollPaddingBottom) || 0,
            cssTopbarH: parseFloat(rootStyle.getPropertyValue('--topbar-h')) || 0,
            cssReaderBarH: parseFloat(rootStyle.getPropertyValue('--reader-bar-h')) || 0,
            cssReadPlayerH: parseFloat(rootStyle.getPropertyValue('--read-player-h')) || 0,
            details,
        };
    }""")


def _open_route(page, base_url: str, route_hash: str, *, open_player: bool = False) -> None:
    page.goto(f"{base_url}/{route_hash}", wait_until="domcontentloaded")
    if route_hash.startswith("#/read/"):
        page.wait_for_selector("#prose .sent", timeout=15000)
        if open_player:
            page.locator("#btn-read-aloud").click()
            page.wait_for_selector("#read-player:not([hidden])", timeout=5000)
    else:
        page.wait_for_selector("#view", timeout=15000)
        page.wait_for_function(
            "() => document.getElementById('view')?.getAttribute('aria-busy') === 'false'",
            timeout=15000,
        )
    page.wait_for_timeout(150)


def test_mobile_chrome_reflow_focus_and_compact_player() -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    chrome_path = shutil.which("google-chrome") or shutil.which("chromium") or "/usr/bin/google-chrome"
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome binary not available")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    routes = [
        ("#/library", False),
        ("#/review", False),
        ("#/cards", False),
        ("#/stats", False),
        ("#/read/es-morning-market-conversation", False),
        ("#/read/ja-ko-morning-market", True),
    ]

    with tempfile.TemporaryDirectory(prefix="diglota-mobile-chrome-") as tmpdir:
        env = os.environ.copy()
        env["DIGLOT_DATA"] = tmpdir
        env["DIGLOT_CORPUS"] = str(ROOT / "corpus")
        env["DIGLOT_PAIR"] = "en-es"
        env["DIGLOT_NO_BROWSER"] = "1"
        server_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.server:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT / "packages" / "core",
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _wait_for_server(base_url)

            with playwright.sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=chrome_path,
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage"],
                )

                # 1. 320x256 (400% zoom reflow): 0px persistent chrome, 0 overflow, 0 obscured focus targets
                ctx_zoom = browser.new_context(viewport={"width": 320, "height": 256})
                page_zoom = ctx_zoom.new_page()
                page_errors: list[str] = []
                page_zoom.on("pageerror", lambda exc: page_errors.append(str(exc)))

                for route_hash, open_player in routes:
                    _open_route(page_zoom, base_url, route_hash, open_player=open_player)
                    m = _measure_persistent_chrome(page_zoom)
                    assert m["persistentH"] == 0, f"320x256 {route_hash} must have 0px persistent chrome: {m}"
                    assert m["overflow"] is False, f"320x256 {route_hash} has horizontal overflow: {m}"
                    assert m["cssTopbarH"] == 0
                    assert m["cssReaderBarH"] == 0
                    assert m["cssReadPlayerH"] == 0

                # On ja-ko Reader with #reader-aids + #read-player active at 320x256:
                # 0 of 20 forward-tabbed and 0 of 15 backward-tabbed controls are obscured by sticky/fixed bars.
                assert page_zoom.locator("#reader-aids").is_visible()
                assert page_zoom.locator("#read-player").is_visible()

                def check_active_not_obscured() -> bool:
                    return bool(page_zoom.evaluate("""() => {
                        const el = document.activeElement;
                        if (!el || el === document.body) return true;
                        const r = el.getBoundingClientRect();
                        if (r.width === 0 || r.height === 0) return true;
                        const bars = [
                            document.querySelector('.topbar'),
                            document.getElementById('reader-bar'),
                            document.getElementById('read-player'),
                        ].filter((b) => {
                            if (!b || b.hidden) return false;
                            const s = getComputedStyle(b);
                            return s.display !== 'none' && (s.position === 'fixed' || s.position === 'sticky');
                        });
                        for (const bar of bars) {
                            if (bar.contains(el)) continue;
                            const br = bar.getBoundingClientRect();
                            const overlapX = Math.max(0, Math.min(r.right, br.right) - Math.max(r.left, br.left));
                            const overlapY = Math.max(0, Math.min(r.bottom, br.bottom) - Math.max(r.top, br.top));
                            if (overlapX * overlapY >= r.width * r.height * 0.99) return false;
                        }
                        return true;
                    }"""))

                page_zoom.locator("#reader-back").focus()
                for _ in range(20):
                    assert check_active_not_obscured(), "Forward-tabbed focus target obscured at 320x256"
                    page_zoom.keyboard.press("Tab")
                for _ in range(15):
                    assert check_active_not_obscured(), "Backward-tabbed focus target obscured at 320x256"
                    page_zoom.keyboard.press("Shift+Tab")

                assert page_errors == [], f"Unexpected page errors at 320x256: {page_errors}"
                ctx_zoom.close()

                # 2. 375x667 mobile portrait: <= 25% persistent chrome, single-row <= 48px #read-player + Options popover
                ctx_375 = browser.new_context(viewport={"width": 375, "height": 667}, has_touch=True, is_mobile=True)
                page_375 = ctx_375.new_page()
                for route_hash, open_player in routes:
                    _open_route(page_375, base_url, route_hash, open_player=open_player)
                    m = _measure_persistent_chrome(page_375)
                    assert m["persistentPct"] <= 25.0, f"375x667 {route_hash} persistent chrome > 25%: {m}"
                    assert m["overflow"] is False, f"375x667 {route_hash} horizontal overflow: {m}"

                # Verify compact single-row #read-player <= 48px and Options popover controls
                player_box = page_375.locator("#read-player").bounding_box()
                assert player_box is not None and player_box["height"] <= 48, (
                    f"Expected compact #read-player height <= 48px at 375x667, got {player_box}"
                )
                assert page_375.locator("#player-voices-btn").text_content().strip() == "Options"
                assert page_375.locator("#player-voices-btn").get_attribute("aria-expanded") == "false"

                # Open Options popover via tap
                page_375.locator("#player-voices-btn").tap()
                page_375.wait_for_selector("#player-voices-popover:not([hidden])", timeout=5000)
                assert page_375.locator("#player-voices-btn").get_attribute("aria-expanded") == "true"
                assert page_375.locator("#player-voices-popover #player-voice").is_visible()
                assert page_375.locator("#player-voices-popover #player-base-voice").is_visible()
                assert page_375.locator("#player-voices-popover #player-rate").is_visible()
                assert page_375.locator("#player-voices-popover #player-target-only").is_visible()

                # Interact with speed and Target only inside popover
                page_375.locator("#player-voices-popover #player-rate").tap()
                assert page_375.locator("#player-rate").text_content().strip() == "1.2×"
                assert page_375.locator("#player-rate").get_attribute("aria-label") == "Playback speed 1.2×"
                page_375.locator("#player-voices-popover #player-target-only").tap()
                assert page_375.locator("#player-target-only").get_attribute("aria-pressed") == "true"

                # Escape closes popover and restores focus to Options button without closing #read-player
                page_375.keyboard.press("Escape")
                page_375.wait_for_selector("#player-voices-popover", state="hidden", timeout=5000)
                assert page_375.locator("#read-player").is_visible()
                assert page_375.locator("#player-voices-btn").get_attribute("aria-expanded") == "false"
                assert page_375.evaluate("() => document.activeElement?.id") == "player-voices-btn"

                # Keyboard shortcuts still work on narrow viewport (F fades base, Esc stops reading)
                page_375.keyboard.press("f")
                assert page_375.evaluate("() => document.body.classList.contains('reading-mode-fade')") is True
                page_375.keyboard.press("f")
                assert page_375.evaluate("() => document.body.classList.contains('reading-mode-fade')") is False
                page_375.keyboard.press("Escape")
                page_375.wait_for_selector("#read-player", state="hidden", timeout=5000)
                ctx_375.close()

                # 3. 320x568 small mobile portrait & 667x375 mobile landscape: <= 25% chrome & 0 overflow
                for vw, vh in [(320, 568), (667, 375)]:
                    ctx_m = browser.new_context(viewport={"width": vw, "height": vh})
                    page_m = ctx_m.new_page()
                    for route_hash, open_player in routes:
                        _open_route(page_m, base_url, route_hash, open_player=open_player)
                        m = _measure_persistent_chrome(page_m)
                        assert m["persistentPct"] <= 25.0, f"{vw}x{vh} {route_hash} persistent chrome > 25%: {m}"
                        assert m["overflow"] is False, f"{vw}x{vh} {route_hash} horizontal overflow: {m}"
                        if vh <= 500:
                            assert m["persistentH"] == 0, f"{vw}x{vh} {route_hash} must have 0px persistent chrome: {m}"
                        elif open_player:
                            pbox = page_m.locator("#read-player").bounding_box()
                            assert pbox is not None and pbox["height"] <= 48, (
                                f"Expected #read-player <= 48px at {vw}x{vh}, got {pbox}"
                            )
                    ctx_m.close()

                # 4. 1280x800 desktop: sticky/fixed chrome and synchronized scroll-padding preserved
                ctx_desk = browser.new_context(viewport={"width": 1280, "height": 800})
                page_desk = ctx_desk.new_page()
                _open_route(page_desk, base_url, "#/library", open_player=False)
                m_lib = _measure_persistent_chrome(page_desk)
                assert m_lib["details"]["topbar"]["position"] == "sticky"
                assert m_lib["cssTopbarH"] >= 60
                assert m_lib["scrollPadTop"] >= 64

                _open_route(page_desk, base_url, "#/read/es-morning-market-conversation", open_player=True)
                m_read = _measure_persistent_chrome(page_desk)
                assert m_read["details"]["reader-bar"]["position"] == "sticky"
                assert m_read["details"]["read-player"]["position"] == "fixed"
                assert m_read["cssReaderBarH"] > 0
                assert m_read["cssReadPlayerH"] > 0
                assert m_read["scrollPadTop"] >= m_read["cssReaderBarH"]
                assert m_read["scrollPadBottom"] >= m_read["cssReadPlayerH"]
                assert page_desk.locator("#player-voices-btn").text_content().strip() == "Voices"
                assert page_desk.locator(".read-player-inner #player-rate").is_visible()
                assert page_desk.locator(".read-player-inner #player-target-only").is_visible()
                ctx_desk.close()

                browser.close()
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()


def test_reader_overlay_focus_contrast_and_short_viewport_reflow() -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    chrome_path = shutil.which("google-chrome") or shutil.which("chromium") or "/usr/bin/google-chrome"
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome binary not available")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    with tempfile.TemporaryDirectory(prefix="diglota-overlay-a11y-") as tmpdir:
        env = os.environ.copy()
        env["DIGLOT_DATA"] = tmpdir
        env["DIGLOT_CORPUS"] = str(ROOT / "corpus")
        env["DIGLOT_PAIR"] = "en-es"
        env["DIGLOT_NO_BROWSER"] = "1"
        server_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.server:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT / "packages" / "core",
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _wait_for_server(base_url)

            with playwright.sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=chrome_path,
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage"],
                )

                # 1. Selection-bar button :focus-visible contrast >= 3:1 across Paper, Sepia, Night
                ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                page = ctx.new_page()
                _open_route(page, base_url, "#/read/es-morning-market-conversation", open_player=False)

                for theme in ("paper", "sepia", "night"):
                    page.evaluate(
                        """(t) => {
                            if (t === 'paper') document.documentElement.removeAttribute('data-theme');
                            else document.documentElement.setAttribute('data-theme', t);
                            const bar = document.getElementById('selection-bar');
                            bar.hidden = false;
                            bar.style.top = '120px';
                            bar.style.left = '120px';
                        }""",
                        theme,
                    )
                    # Trigger keyboard modality so :focus-visible matches
                    page.locator("#selection-bar button").first.focus()
                    page.keyboard.press("Tab")
                    metrics = page.evaluate("""() => {
                        const bar = document.getElementById('selection-bar');
                        const btn = document.activeElement;
                        const canvas = document.createElement('canvas');
                        canvas.width = 1;
                        canvas.height = 1;
                        const ctx2d = canvas.getContext('2d');
                        const toRgb = (cssColor) => {
                            ctx2d.clearRect(0, 0, 1, 1);
                            ctx2d.fillStyle = cssColor;
                            ctx2d.fillRect(0, 0, 1, 1);
                            return Array.from(ctx2d.getImageData(0, 0, 1, 1).data.slice(0, 3));
                        };
                        const relLum = ([r, g, b]) => {
                            const lin = [r, g, b].map((c) => {
                                const s = c / 255;
                                return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
                            });
                            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
                        };
                        const bgStyle = getComputedStyle(bar).backgroundColor;
                        const btnStyle = getComputedStyle(btn);
                        const l1 = relLum(toRgb(bgStyle));
                        const l2 = relLum(toRgb(btnStyle.outlineColor));
                        const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
                        return {
                            inBar: bar.contains(btn),
                            focusVisible: btn.matches(':focus-visible'),
                            outlineStyle: btnStyle.outlineStyle,
                            outlineWidth: btnStyle.outlineWidth,
                            outlineOffset: btnStyle.outlineOffset,
                            ratio,
                        };
                    }""")
                    assert metrics["inBar"] is True
                    assert metrics["focusVisible"] is True, f"{theme}: expected :focus-visible on selection-bar button"
                    assert metrics["outlineStyle"] == "solid"
                    assert metrics["outlineOffset"] == "-2px"
                    assert metrics["ratio"] >= 3.0, (
                        f"{theme}: selection-bar focus contrast {metrics['ratio']:.2f}:1 < 3.0:1"
                    )
                ctx.close()

                # 2. 320x256 short-viewport reflow: player row, voices popover cap, and toast stack cap
                ctx_320 = browser.new_context(viewport={"width": 320, "height": 256})
                page_320 = ctx_320.new_page()
                _open_route(page_320, base_url, "#/read/es-morning-market-conversation", open_player=True)

                player_closed = page_320.evaluate("""() => {
                    const player = document.getElementById('read-player');
                    const inner = player.querySelector('.read-player-inner');
                    const innerStyle = getComputedStyle(inner);
                    return {
                        playerHeight: player.getBoundingClientRect().height,
                        flexWrap: innerStyle.flexWrap,
                        overflowX: innerStyle.overflowX,
                        pageOverflow: document.documentElement.scrollWidth > window.innerWidth,
                    };
                }""")
                assert player_closed["playerHeight"] <= 56, f"320x256 player too tall: {player_closed}"
                assert player_closed["flexWrap"] == "nowrap"
                assert player_closed["overflowX"] == "auto"
                assert player_closed["pageOverflow"] is False

                # Open voices popover and verify height cap + keyboard scrollability
                page_320.locator("#player-voices-btn").click()
                page_320.wait_for_selector("#player-voices-popover:not([hidden])", timeout=5000)
                popover_metrics = page_320.evaluate("""() => {
                    const player = document.getElementById('read-player');
                    const pop = document.getElementById('player-voices-popover');
                    const popStyle = getComputedStyle(pop);
                    return {
                        playerHeight: player.getBoundingClientRect().height,
                        popHeight: pop.getBoundingClientRect().height,
                        overflowY: popStyle.overflowY,
                        pageOverflow: document.documentElement.scrollWidth > window.innerWidth,
                    };
                }""")
                assert popover_metrics["popHeight"] <= 128.5, (
                    f"320x256 #player-voices-popover exceeded 50dvh (128px): {popover_metrics}"
                )
                assert popover_metrics["playerHeight"] < 210, (
                    f"320x256 #read-player with popover should stay well under 256px: {popover_metrics}"
                )
                assert popover_metrics["overflowY"] == "auto"
                assert popover_metrics["pageOverflow"] is False

                # Tab through popover controls and ensure each is reachable
                seen_ids: set[str] = set()
                page_320.locator("#player-voice").focus()
                for _ in range(5):
                    active_id = page_320.evaluate("() => document.activeElement?.id || ''")
                    seen_ids.add(active_id)
                    page_320.keyboard.press("Tab")
                assert {"player-voice", "player-base-voice", "player-rate", "player-target-only"} <= seen_ids

                # Fire 4 simultaneous toasts and verify <= 35% height cap with newest toast visible
                page_320.evaluate("""() => {
                    const host = document.getElementById('toasts');
                    host.innerHTML = '';
                    for (let i = 1; i <= 4; i++) {
                        const t = document.createElement('div');
                        t.className = 'toast';
                        t.textContent = `Toast notification message number ${i} for reflow check`;
                        host.append(t);
                    }
                }""")
                page_320.wait_for_timeout(250)
                toast_metrics = page_320.evaluate("""() => {
                    const host = document.getElementById('toasts');
                    const hostRect = host.getBoundingClientRect();
                    const newestRect = host.lastElementChild.getBoundingClientRect();
                    const hostStyle = getComputedStyle(host);
                    return {
                        hostHeight: hostRect.height,
                        maxAllowed: window.innerHeight * 0.35 + 1,
                        overflow: hostStyle.overflow,
                        newestTop: newestRect.top,
                        newestBottom: newestRect.bottom,
                        hostTop: hostRect.top,
                        hostBottom: hostRect.bottom,
                    };
                }""")
                assert toast_metrics["hostHeight"] <= toast_metrics["maxAllowed"], (
                    f"320x256 #toasts exceeded 35dvh cap: {toast_metrics}"
                )
                assert toast_metrics["overflow"] == "hidden"
                assert toast_metrics["newestTop"] >= toast_metrics["hostTop"] - 1
                assert toast_metrics["newestBottom"] <= toast_metrics["hostBottom"] + 1

                ctx_320.close()
                browser.close()
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
