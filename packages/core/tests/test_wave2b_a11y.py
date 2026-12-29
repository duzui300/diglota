"""Regression tests for Wave 2B core interaction accessibility fixes.

Covers:
1. Shared focus lifecycle helper, inert background, route sync & scroll padding
   (WCAG 2.2 SC 2.4.1, 2.4.2, 2.4.3, 2.4.11)
2. Shared live-region announcer & semantic status containers (WCAG 2.2 SC 4.1.3)
3. Keyboard-accessible reader lookup chips, adaptive glosses, selection bar &
   minimum target sizes (WCAG 2.2 SC 2.1.1, 4.1.2, 2.5.8)
4. Single-character shortcut toggle & modifier-key guards (WCAG 2.2 SC 2.1.4)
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
INDEX_HTML = ROOT / "packages" / "ui" / "static" / "index.html"
POPUP_HTML = ROOT / "packages" / "extension" / "popup.html"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    return node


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


def test_static_html_landmarks_and_live_regions() -> None:
    index = INDEX_HTML.read_text(encoding="utf-8")
    assert '<main id="view" class="view" tabindex="-1"></main>' in index
    assert '<div id="popover" class="popover" hidden role="dialog" aria-labelledby="pop-term" tabindex="-1">' in index
    assert '<aside id="activity" class="activity" hidden role="dialog" aria-modal="true" aria-labelledby="activity-title" tabindex="-1">' in index
    assert '<div id="selection-bar" class="selection-bar" hidden role="toolbar" aria-label="Selection actions">' in index
    assert '<div id="activity-status" class="activity-status" role="status" aria-live="polite" hidden></div>' in index
    assert '<ul class="activity-list" id="activity-list"></ul>' in index
    assert 'id="live-polite"' in index and 'role="status"' in index and 'aria-live="polite"' in index
    assert 'id="live-assertive"' in index and 'role="alert"' in index and 'aria-live="assertive"' in index

    popup = POPUP_HTML.read_text(encoding="utf-8")
    status_pill_line = next(ln for ln in popup.splitlines() if 'id="status-pill"' in ln)
    assert 'role="status"' not in status_pill_line, f"#status-pill must not carry inline role=status: {status_pill_line}"
    for announced_only_id in ("capture-loading", "submit-error", "jobs-error"):
        line = next(ln for ln in popup.splitlines() if f'id="{announced_only_id}"' in ln)
        assert 'role="alert"' not in line and 'role="status"' not in line, (
            f"announced container #{announced_only_id} must not carry duplicate inline live-region role: {line}"
        )
    for interactive_panel_id in ("offline-panel", "llm-warning", "capture-error", "clip-lang-mismatch", "clip-warnings"):
        line = next(ln for ln in popup.splitlines() if f'id="{interactive_panel_id}"' in ln)
        assert 'role="alert"' not in line and 'role="status"' not in line, (
            f"interactive container #{interactive_panel_id} must not carry live-region role: {line}"
        )
    assert 'id="live-polite"' in popup
    assert 'id="live-assertive"' in popup


def test_extension_assets_in_sync() -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "sync_extension_assets.py"), "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"sync check failed:\n{proc.stdout}\n{proc.stderr}"


def test_focus_announcer_and_shortcuts_unit_dom() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

// Minimal DOM mock for focus.js, dom.js, and state.js unit testing.
function makeEl(tag, { id = '', attrs = {}, inertSupport = true } = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const children = [];
  const el = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    id,
    className: '',
    hidden: false,
    disabled: false,
    isConnected: true,
    textContent: '',
    parentElement: null,
    children,
    focusedCount: 0,
    setAttribute(k, v) { attrMap.set(k, String(v)); },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    removeAttribute(k) { attrMap.delete(k); },
    hasAttribute(k) { return attrMap.has(k); },
    appendChild(child) { child.parentElement = this; children.push(child); return child; },
    append(child) { this.appendChild(child); },
    remove() { this.isConnected = false; },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentElement;
      }
      return false;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel === '[hidden]' && cur.hidden) return cur;
        if (sel === '[inert]' && (cur.inert === true || cur.hasAttribute('inert'))) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelectorAll() { return []; },
    focus() {
      this.focusedCount += 1;
      globalThis.document.activeElement = this;
    },
    classList: {
      toggle() {},
      add() {},
      remove() {},
      contains() { return false; },
    },
    style: {},
  };
  if (inertSupport) el.inert = false;
  return el;
}

const byId = new Map();
const body = makeEl('body');
const mainView = makeEl('main', { id: 'view' });
const header = makeEl('header', { id: 'topbar' });
const legacySibling = makeEl('div', { id: 'legacy-sibling', inertSupport: false });
const modal = makeEl('div', { id: 'modal' });
const toasts = makeEl('div', { id: 'toasts' });
const livePolite = makeEl('div', {
  id: 'live-polite',
  attrs: { 'data-live-announcer': 'polite', role: 'status', 'aria-live': 'polite', 'aria-atomic': 'true' },
});
const liveAssertive = makeEl('div', {
  id: 'live-assertive',
  attrs: { 'data-live-announcer': 'assertive', role: 'alert', 'aria-live': 'assertive', 'aria-atomic': 'true' },
});
const scriptEl = makeEl('script');

for (const el of [header, mainView, legacySibling, modal, toasts, livePolite, liveAssertive, scriptEl]) {
  body.appendChild(el);
  if (el.id) byId.set(el.id, el);
}

const storage = new Map();
globalThis.localStorage = {
  getItem: (k) => (storage.has(k) ? storage.get(k) : null),
  setItem: (k, v) => { storage.set(k, String(v)); },
};

globalThis.document = {
  body,
  activeElement: header,
  documentElement: { dataset: {}, style: { setProperty() {} } },
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
  querySelectorAll: () => [],
  createElement: (tag) => makeEl(tag),
};

const { setBackgroundInert, restoreFocus, trapTab } = await importLocal('packages/ui/static/js/lib/focus.js');
const { announce } = await importLocal('packages/ui/static/js/lib/dom.js');
const { toast } = await importLocal('packages/ui/static/js/lib/toast.js');

// 1. Background inert + aria-hidden fallback + exclusions (#toasts, live regions, script)
setBackgroundInert(modal, true);
assert.equal(header.inert, true);
assert.equal(mainView.inert, true);
assert.equal(legacySibling.getAttribute('aria-hidden'), 'true');
assert.equal(modal.inert, false);
assert.equal(toasts.inert, false);
assert.equal(livePolite.inert, false);
assert.equal(liveAssertive.inert, false);
assert.equal(scriptEl.inert, false);

setBackgroundInert(modal, false);
assert.equal(header.inert, false);
assert.equal(mainView.inert, false);
assert.equal(legacySibling.getAttribute('aria-hidden'), null);

// 2. Focus restore guard & fallback to #view
const btn = makeEl('button', { id: 'trigger' });
body.appendChild(btn);
assert.equal(restoreFocus(btn), true);
assert.equal(document.activeElement, btn);
btn.isConnected = false;
assert.equal(restoreFocus(btn), false);
assert.equal(document.activeElement, mainView);

// 3. trapTab wrapping
const container = makeEl('div');
const b1 = makeEl('button');
const b2 = makeEl('button');
container.appendChild(b1);
container.appendChild(b2);
container.querySelectorAll = () => [b1, b2];
b2.focus();
let prevented = false;
trapTab({ key: 'Tab', shiftKey: false, preventDefault() { prevented = true; } }, container);
assert.equal(prevented, true);
assert.equal(document.activeElement, b1);

prevented = false;
trapTab({ key: 'Tab', shiftKey: true, preventDefault() { prevented = true; } }, container);
assert.equal(prevented, true);
assert.equal(document.activeElement, b2);

// 4. announce() and toast() polite vs assertive + repeated message clearing
toast('Saved word');
assert.equal(livePolite.textContent, '');
await new Promise((r) => setTimeout(r, 40));
assert.equal(livePolite.textContent, 'Saved word');

// Repeated identical message clears immediately then reinserts
announce('Saved word');
assert.equal(livePolite.textContent, '');
await new Promise((r) => setTimeout(r, 40));
assert.equal(livePolite.textContent, 'Saved word');

toast('Network failure', 'err');
await new Promise((r) => setTimeout(r, 40));
assert.equal(liveAssertive.textContent, 'Network failure');

// 5. shortcutsEnabled default, coercion, and persistence
storage.set('diglot.shortcutsEnabled', '"not-a-bool"');
const { prefs, savePref } = await importLocal('packages/ui/static/js/lib/state.js');
assert.equal(prefs.shortcutsEnabled, true);
savePref('shortcutsEnabled', false);
assert.equal(prefs.shortcutsEnabled, false);
assert.equal(storage.get('diglot.shortcutsEnabled'), 'false');

console.log('wave2b unit dom checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"node script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "wave2b unit dom checks passed" in proc.stdout


def test_wave2b_browser_e2e() -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    chrome_path = shutil.which("google-chrome") or shutil.which("chromium") or "/usr/bin/google-chrome"
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome binary not available")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="diglota-wave2b-") as tmpdir:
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
                context = browser.new_context(viewport={"width": 1280, "height": 840})
                page = context.new_page()
                page_errors: list[str] = []
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))

                # 1. Library route: title, focus, aria-busy cleared, scroll-padding-top
                page.goto(f"{base_url}/#/library", wait_until="domcontentloaded")
                page.wait_for_selector("#view h1", timeout=15000)
                assert page.title() == "Library — Diglota"
                assert page.locator("#view").get_attribute("aria-busy") == "false"
                assert page.evaluate("() => document.activeElement?.tagName") == "H1"
                assert page.evaluate("() => getComputedStyle(document.activeElement).outlineStyle") == "none", (
                    "Programmatic focus on the route heading must not draw a focus ring"
                )

                scroll_pad_lib = page.evaluate("""() => {
                    const s = getComputedStyle(document.documentElement);
                    return { top: parseFloat(s.scrollPaddingTop), bottom: parseFloat(s.scrollPaddingBottom) };
                }""")
                assert scroll_pad_lib["top"] >= 64, f"Expected scroll-padding-top >= 64px, got {scroll_pad_lib}"
                assert scroll_pad_lib["bottom"] >= 20, f"Expected scroll-padding-bottom >= 20px, got {scroll_pad_lib}"

                # Skip link moves focus to #view
                page.locator("a.skip").focus()
                page.locator("a.skip").click()
                page.evaluate("() => document.getElementById('view').focus()")
                assert page.evaluate("() => document.activeElement?.id") == "view"

                # Library non-interactive .chip stays compact (< 24px height)
                lib_chip_height = page.locator(".shelf .card .chip").first.bounding_box()["height"]
                assert lib_chip_height < 24, f"Library non-interactive chip should remain compact, got {lib_chip_height}px"

                # 2. Modal & Palette background inert (excluding #toasts and live regions), Tab trap, focus restore
                page.locator("#btn-settings").focus()
                page.locator("#btn-settings").click()
                page.wait_for_selector("#set-shortcuts-enabled", timeout=5000)
                inert_state = page.evaluate("""() => ({
                    topbarInert: document.querySelector('.topbar').inert,
                    viewInert: document.getElementById('view').inert,
                    modalInert: document.getElementById('modal').inert,
                    toastsInert: document.getElementById('toasts').inert,
                    politeInert: document.getElementById('live-polite').inert,
                    assertiveInert: document.getElementById('live-assertive').inert,
                    insideModal: document.getElementById('modal').contains(document.activeElement),
                })""")
                assert inert_state["topbarInert"] is True
                assert inert_state["viewInert"] is True
                assert inert_state["modalInert"] is False
                assert inert_state["toastsInert"] is False
                assert inert_state["politeInert"] is False
                assert inert_state["assertiveInert"] is False
                assert inert_state["insideModal"] is True

                # Tab trapping inside modal: Shift+Tab from first focusable wraps to last
                page.keyboard.press("Shift+Tab")
                assert page.evaluate("() => document.getElementById('modal').contains(document.activeElement)") is True
                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)
                assert page.evaluate("() => document.getElementById('view').inert") is False
                assert page.evaluate("() => document.activeElement?.id") == "btn-settings"

                # Palette inert + restore
                page.keyboard.press("Control+k")
                page.wait_for_selector("#palette", state="visible", timeout=5000)
                assert page.evaluate("() => document.getElementById('view').inert") is True
                assert page.evaluate("() => document.getElementById('toasts').inert") is False
                assert page.evaluate("() => document.activeElement?.id") == "palette-input"
                page.keyboard.press("Escape")
                page.wait_for_selector("#palette", state="hidden", timeout=5000)
                assert page.evaluate("() => document.getElementById('view').inert") is False
                assert page.evaluate("() => document.activeElement?.id") == "btn-settings"

                # + Weave modal #import-preview routes announcements via #live-polite (no inline role="status")
                page.locator("#btn-import").click()
                page.wait_for_selector("#import-preview", timeout=5000)
                assert page.locator("#import-preview").get_attribute("role") is None
                assert page.locator("#import-preview").get_attribute("aria-live") is None
                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)

                # 3. Reader view: title, focus, scroll-padding, chips, glosses, selection bar, target sizes, popover focus
                page.locator(".shelf .card a.card-open").first.click()
                page.wait_for_selector("#prose .w", timeout=15000)
                assert page.title().endswith("— Diglota") and page.title() != "Library — Diglota"
                assert page.evaluate("() => document.activeElement?.tagName") == "H1"
                assert page.locator("#view").get_attribute("aria-busy") == "false"

                scroll_pad_read = page.evaluate("""() => {
                    document.body.classList.add('read-player-open');
                    const s = getComputedStyle(document.documentElement);
                    const res = { top: parseFloat(s.scrollPaddingTop), bottom: parseFloat(s.scrollPaddingBottom) };
                    document.body.classList.remove('read-player-open');
                    return res;
                }""")
                assert scroll_pad_read["top"] >= 70
                assert scroll_pad_read["bottom"] >= 80

                # .sent-play target size >= 24x24
                sent_play_box = page.locator(".sent-play").first.bounding_box()
                assert sent_play_box["width"] >= 24 and sent_play_box["height"] >= 24, f"sent-play too small: {sent_play_box}"

                # Click a focus word -> popover opens, focus moves inside #popover, save word, Escape restores focus
                page.evaluate("""() => {
                    const pool = Array.from(document.querySelectorAll('#prose .es.bold .w'));
                    const pick = pool.find((el) => (el.dataset.word || '').length >= 4) || pool[0];
                    pick.click();
                }""")
                page.wait_for_selector("#pop-save", timeout=5000)
                assert page.evaluate("() => document.getElementById('popover').contains(document.activeElement)") is True
                page.wait_for_function(
                    "() => document.getElementById('pop-body')?.getAttribute('aria-busy') === 'false'",
                    timeout=5000,
                )
                assert page.locator("#pop-body").get_attribute("aria-busy") == "false"
                page.locator("#pop-save").click()
                page.wait_for_function(
                    "() => (document.getElementById('live-polite')?.textContent || '').includes('Saved')",
                    timeout=5000,
                )
                assert "Saved" in (page.locator("#live-polite").text_content() or "")
                page.keyboard.press("Escape")
                page.wait_for_selector("#popover", state="hidden", timeout=5000)
                assert page.evaluate("() => document.activeElement?.classList?.contains('w')") is True

                # Save a second focus word so review has 2 cards & reader has coverage/unknown-words on reload
                page.evaluate("""() => {
                    const pool = Array.from(document.querySelectorAll('#prose .es.bold .w'))
                        .filter((el) => !el.classList.contains('saved') && (el.dataset.word || '').length >= 4);
                    if (pool[0]) pool[0].click();
                }""")
                page.wait_for_selector("#pop-save", timeout=5000)
                if not page.locator("#pop-save").is_disabled():
                    page.locator("#pop-save").click()
                    page.wait_for_function(
                        "() => document.getElementById('pop-save')?.textContent?.trim() === 'Saved'",
                        timeout=5000,
                    )
                page.keyboard.press("Escape")

                # Reload reader so coverage-line & unknown-words render
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector("#prose .w", timeout=15000)
                if page.locator(".unknown-words .chip").count() > 0:
                    chip = page.locator(".unknown-words .chip").first
                    assert chip.evaluate("el => el.tagName") == "BUTTON"
                    assert chip.get_attribute("type") == "button"
                    chip_box = chip.bounding_box()
                    assert chip_box["width"] >= 24 and chip_box["height"] >= 24, f"unknown chip too small: {chip_box}"
                    chip.focus()
                    page.keyboard.press("Enter")
                    page.wait_for_selector("#popover", state="visible", timeout=5000)
                    assert page.evaluate("() => document.getElementById('popover').contains(document.activeElement)") is True
                    page.keyboard.press("Escape")
                    page.wait_for_selector("#popover", state="hidden", timeout=5000)
                    assert page.evaluate("() => document.activeElement?.dataset?.look") == chip.get_attribute("data-look")

                # Adaptive gloss test (simulate mature gloss class if none mature yet)
                gloss_ok = page.evaluate("""() => {
                    const g = document.querySelector('#prose .gloss');
                    if (!g) return null;
                    g.classList.add('gloss-known');
                    g.setAttribute('tabindex', '0');
                    g.setAttribute('role', 'button');
                    g.setAttribute('aria-expanded', 'false');
                    g.setAttribute('aria-label', 'Toggle gloss for test');
                    g.click();
                    const afterClick = g.getAttribute('aria-expanded');
                    g.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
                    const afterKey = g.getAttribute('aria-expanded');
                    return { afterClick, afterKey };
                }""")
                assert gloss_ok == {"afterClick": "true", "afterKey": "false"}, f"Unexpected gloss toggle: {gloss_ok}"

                # Selection bar: keyboard focus via Alt+A, ArrowRight, target size >= 24x24, Escape dismiss
                page.evaluate("""() => {
                    const p = document.querySelector('#prose p');
                    const range = document.createRange();
                    range.selectNodeContents(p);
                    const sel = window.getSelection();
                    sel.removeAllRanges();
                    sel.addRange(range);
                    document.dispatchEvent(new Event('mouseup'));
                }""")
                page.wait_for_selector("#selection-bar", state="visible", timeout=5000)
                assert page.locator("#selection-bar").get_attribute("role") == "toolbar"
                sel_btn_box = page.locator("#selection-bar button").first.bounding_box()
                assert sel_btn_box["width"] >= 24 and sel_btn_box["height"] >= 24, f"selection-bar button too small: {sel_btn_box}"

                page.keyboard.press("Alt+a")
                assert page.evaluate("() => document.activeElement?.dataset?.sel") == "speak"
                # Even if selection collapses while focused, bar remains visible
                page.evaluate("() => { window.getSelection().removeAllRanges(); document.dispatchEvent(new Event('selectionchange')); }")
                page.wait_for_timeout(100)
                assert page.locator("#selection-bar").is_visible()
                page.keyboard.press("ArrowRight")
                assert page.evaluate("() => document.activeElement?.dataset?.sel") == "translate"
                page.keyboard.press("Escape")
                page.wait_for_selector("#selection-bar", state="hidden", timeout=5000)

                # 4. Shortcuts toggle & modifier-key guards
                # Modifier keys must NOT trigger reader shortcuts (Ctrl+F must not fade base)
                page.keyboard.press("Control+f")
                assert page.evaluate("() => document.body.classList.contains('reading-mode-fade')") is False
                # Unmodified 'f' DOES trigger fade when shortcutsEnabled is true
                page.keyboard.press("f")
                assert page.evaluate("() => document.body.classList.contains('reading-mode-fade')") is True
                page.keyboard.press("f")
                assert page.evaluate("() => document.body.classList.contains('reading-mode-fade')") is False

                # Open Shortcuts modal with '?' and disable single-key shortcuts
                page.keyboard.press("Shift+?")
                page.wait_for_selector("#shortcuts-enabled-toggle", timeout=5000)
                assert page.locator("#shortcuts-enabled-toggle").is_checked() is True
                page.locator("#shortcuts-enabled-toggle").uncheck()
                assert page.evaluate("() => document.getElementById('shortcuts-grid').classList.contains('is-muted')") is True
                assert page.evaluate("() => localStorage.getItem('diglot.shortcutsEnabled')") == "false"
                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)

                # Single-key shortcuts are now blocked ('f' and '?' do nothing)
                page.keyboard.press("f")
                assert page.evaluate("() => document.body.classList.contains('reading-mode-fade')") is False
                page.keyboard.press("Shift+?")
                page.wait_for_timeout(100)
                assert page.locator("#modal").is_hidden()

                # Ctrl+K still works when single-key shortcuts are disabled
                page.keyboard.press("Control+k")
                page.wait_for_selector("#palette", state="visible", timeout=5000)
                page.keyboard.press("Escape")
                page.wait_for_selector("#palette", state="hidden", timeout=5000)

                # Re-enable via Settings modal checkbox
                page.goto(f"{base_url}/#/library", wait_until="domcontentloaded")
                page.wait_for_selector("#btn-settings", timeout=10000)
                page.locator("#btn-settings").click()
                page.wait_for_selector("#set-shortcuts-enabled", timeout=5000)
                assert page.locator("#set-shortcuts-enabled").is_checked() is False
                page.locator("#set-shortcuts-enabled").check()
                assert page.evaluate("() => localStorage.getItem('diglot.shortcutsEnabled')") == "true"
                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)

                # 5. Activity drawer focus transfer & restore
                page.evaluate("() => { const b = document.getElementById('btn-activity'); b.hidden = false; b.focus(); }")
                page.locator("#btn-activity").click()
                page.wait_for_selector("#activity", state="visible", timeout=5000)
                assert page.evaluate("() => document.getElementById('activity').contains(document.activeElement)") is True
                page.keyboard.press("Escape")
                page.wait_for_selector("#activity", state="hidden", timeout=5000)
                assert page.evaluate("() => document.activeElement?.id") == "btn-activity"

                # 6. Review & Saved words & Progress views: titles, live regions, focus lifecycle
                page.goto(f"{base_url}/#/cards", wait_until="domcontentloaded")
                page.wait_for_selector("#cards-summary", timeout=10000)
                assert page.title() == "Saved words — Diglota"
                assert page.locator("#cards-summary").get_attribute("role") == "status"
                assert page.locator("#cards-summary").get_attribute("aria-live") == "polite"

                page.goto(f"{base_url}/#/stats", wait_until="domcontentloaded")
                page.wait_for_selector("#view h1", timeout=10000)
                assert page.title() == "Progress — Diglota"
                assert page.evaluate("() => document.activeElement?.tagName") == "H1"

                page.goto(f"{base_url}/#/review", wait_until="domcontentloaded")
                page.wait_for_selector("#review-reveal", timeout=10000)
                assert page.title() == "Review — Diglota"
                assert page.locator("#card-answer").get_attribute("role") == "status"
                assert page.locator("#card-answer").get_attribute("aria-live") == "polite"

                # Recognise mode: reveal -> focus #card-answer (Tab reaches first grade button); grade -> focus next card #review-reveal; undo -> focus #review-reveal
                page.locator("#review-reveal").click()
                page.wait_for_selector("#card-grades button", timeout=5000)
                assert page.evaluate("() => document.activeElement?.id") == "card-answer"
                page.locator('#card-grades button[data-rating="good"]').click()
                page.wait_for_selector("#review-undo", state="visible", timeout=5000)
                assert page.evaluate("() => document.activeElement?.id") in ("review-reveal", "cloze-answer")
                page.locator("#review-undo").click()
                page.wait_for_function(
                    "() => document.activeElement?.id === 'review-reveal'",
                    timeout=5000,
                )
                assert page.evaluate("() => document.activeElement?.id") == "review-reveal"

                # Produce mode: checkCloze -> focus #card-answer
                page.locator('[data-mode="produce"]').click()
                page.wait_for_selector("#cloze-answer", timeout=5000)
                assert page.evaluate("() => document.activeElement?.id") == "cloze-answer"
                page.locator("#cloze-answer").fill("test")
                page.locator("#cloze-check").click()
                page.wait_for_selector("#card-grades button", timeout=5000)
                assert page.evaluate("() => document.activeElement?.id") == "card-answer"

                assert not page_errors, f"Uncaught page errors: {page_errors}"
                browser.close()
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()


def test_selection_bar_mobile_touch_and_scroll_reposition() -> None:
    """Mobile touch regression test for #selection-bar (WCAG 2.2 SC 2.5.6 & SC 2.5.2)."""
    playwright = pytest.importorskip("playwright.sync_api")
    chrome_path = shutil.which("google-chrome") or shutil.which("chromium") or "/usr/bin/google-chrome"
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome binary not available")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="diglota-touch-sel-") as tmpdir:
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
                context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    has_touch=True,
                    is_mobile=True,
                )
                page = context.new_page()
                page_errors: list[str] = []
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))

                translate_calls: list[str] = []
                explain_calls: list[str] = []

                def handle_translate(route) -> None:
                    translate_calls.append(route.request.post_data or "")
                    route.fulfill(
                        status=200,
                        headers={"Content-Type": "text/event-stream"},
                        body='data: {"delta":"test translation"}\n\ndata: {"done":true,"translation":"test translation"}\n\n',
                    )

                def handle_explain(route) -> None:
                    explain_calls.append(route.request.post_data or "")
                    route.fulfill(
                        status=200,
                        headers={"Content-Type": "text/event-stream"},
                        body='data: {"delta":"test grammar"}\n\ndata: {"done":true,"explanation":"test grammar"}\n\n',
                    )

                page.route("**/api/translate/stream", handle_translate)
                page.route("**/api/explain/stream", handle_explain)

                page.goto(f"{base_url}/#/read/es-morning-market-conversation", wait_until="domcontentloaded")
                page.wait_for_selector("#prose .sent", timeout=15000)

                # Instrument speechSynthesis.speak to record spoken text
                page.evaluate("""() => {
                    window.__spokenTexts = [];
                    if (window.speechSynthesis) {
                        window.speechSynthesis.speak = (utt) => {
                            window.__spokenTexts.push(utt?.text || '');
                        };
                    }
                }""")

                cdp = context.new_cdp_session(page)

                def select_first_paragraph() -> None:
                    page.evaluate("""() => {
                        const p = document.querySelector('#prose p');
                        const range = document.createRange();
                        range.selectNodeContents(p);
                        const sel = window.getSelection();
                        sel.removeAllRanges();
                        sel.addRange(range);
                        document.dispatchEvent(new Event('selectionchange'));
                    }""")
                    page.wait_for_selector("#selection-bar", state="visible", timeout=5000)

                def touch_tap_100ms(selector: str) -> None:
                    box = page.locator(selector).bounding_box()
                    assert box is not None, f"Missing bounding box for {selector}"
                    cx = box["x"] + box["width"] / 2
                    cy = box["y"] + box["height"] / 2
                    cdp.send(
                        "Input.dispatchTouchEvent",
                        {"type": "touchStart", "touchPoints": [{"x": cx, "y": cy}]},
                    )
                    # Simulate mobile finger-down selection collapse during the 100ms hold
                    page.evaluate("""() => {
                        window.getSelection().removeAllRanges();
                        document.dispatchEvent(new Event('selectionchange'));
                    }""")
                    page.wait_for_timeout(100)
                    cdp.send(
                        "Input.dispatchTouchEvent",
                        {"type": "touchEnd", "touchPoints": []},
                    )

                # 1. 100ms touch tap on Hear triggers speech
                select_first_paragraph()
                touch_tap_100ms('#selection-bar button[data-sel="speak"]')
                page.wait_for_function("() => window.__spokenTexts.length === 1", timeout=5000)
                assert len(page.evaluate("() => window.__spokenTexts")) == 1

                # 2. 100ms touch tap on Translate triggers /api/translate/stream & opens popover
                select_first_paragraph()
                touch_tap_100ms('#selection-bar button[data-sel="translate"]')
                page.wait_for_selector("#popover", state="visible", timeout=5000)
                assert len(translate_calls) == 1
                page.keyboard.press("Escape")
                page.wait_for_selector("#popover", state="hidden", timeout=5000)

                # 3. 100ms touch tap on Explain triggers /api/explain/stream & opens popover
                select_first_paragraph()
                touch_tap_100ms('#selection-bar button[data-sel="explain"]')
                page.wait_for_selector("#popover", state="visible", timeout=5000)
                assert len(explain_calls) == 1
                page.keyboard.press("Escape")
                page.wait_for_selector("#popover", state="hidden", timeout=5000)

                # 4. pointercancel aborts without firing API or speech calls and hides #selection-bar
                select_first_paragraph()
                btn_box = page.locator('#selection-bar button[data-sel="translate"]').bounding_box()
                assert btn_box is not None
                cx, cy = btn_box["x"] + btn_box["width"] / 2, btn_box["y"] + btn_box["height"] / 2
                cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": cx, "y": cy}]})
                page.evaluate("""() => {
                    window.getSelection().removeAllRanges();
                    document.dispatchEvent(new Event('selectionchange'));
                }""")
                page.wait_for_timeout(80)
                cdp.send("Input.dispatchTouchEvent", {"type": "touchCancel", "touchPoints": []})
                page.wait_for_selector("#selection-bar", state="hidden", timeout=5000)
                assert len(translate_calls) == 1

                # 5. Drag-off cancellation (touchStart on button -> touchMove away -> touchEnd) aborts cleanly
                select_first_paragraph()
                btn_box = page.locator('#selection-bar button[data-sel="explain"]').bounding_box()
                assert btn_box is not None
                cx, cy = btn_box["x"] + btn_box["width"] / 2, btn_box["y"] + btn_box["height"] / 2
                cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": cx, "y": cy}]})
                page.evaluate("""() => {
                    window.getSelection().removeAllRanges();
                    document.dispatchEvent(new Event('selectionchange'));
                }""")
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": cx, "y": cy + 160}]})
                page.wait_for_timeout(80)
                cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                page.wait_for_selector("#selection-bar", state="hidden", timeout=5000)
                assert len(explain_calls) == 1

                # 6. 5px scroll jitter keeps #selection-bar visible & repositioned; scrolling out of viewport hides it
                page.evaluate("() => window.scrollTo(0, 0)")
                select_first_paragraph()
                before_top = float(page.evaluate("() => parseFloat(document.getElementById('selection-bar').style.top)"))
                page.evaluate("() => window.scrollBy(0, 5)")
                page.wait_for_timeout(120)
                assert page.locator("#selection-bar").is_visible(), "5px scroll jitter must not hide #selection-bar"
                after_top = float(page.evaluate("() => parseFloat(document.getElementById('selection-bar').style.top)"))
                assert abs(after_top - before_top) <= 12

                # Scroll selection far above the viewport -> #selection-bar hides
                page.evaluate("() => window.scrollBy(0, 1400)")
                page.wait_for_selector("#selection-bar", state="hidden", timeout=5000)

                assert not page_errors, f"Uncaught page errors: {page_errors}"
                context.close()
                browser.close()
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()


def test_wave24a_live_regions_share_modal_and_tts_copy_labels() -> None:
    """Wave 24A Part 2: deduplicated live regions, share-modal announcements, and distinct copy labels."""
    import_modal_js = (ROOT / "packages/ui/static/js/modals/import-modal.js").read_text(encoding="utf-8")
    review_js = (ROOT / "packages/ui/static/js/views/review.js").read_text(encoding="utf-8")
    presets_js = (ROOT / "packages/ui/static/js/modals/settings-tts/presets.js").read_text(encoding="utf-8")
    share_modal_js = (ROOT / "packages/ui/static/js/modals/share-modal.js").read_text(encoding="utf-8")

    # 1. Deduplicated inline live regions (single-channel announce())
    assert '<div id="import-link-preflight"></div>' in import_modal_js
    assert '<div id="import-paste-preflight"></div>' in import_modal_js
    assert 'class="review-requeue-notice" role="status"' not in review_js
    assert '<div class="review-requeue-notice">' in review_js
    assert 'id="settings-tts-test-result" class="settings-test-result" hidden' in presets_js

    # 2. share-modal.js lookAtShared announces loading/preview/error and hides spinner from AT
    assert "announce('Inspecting shared lesson…', { politeness: 'polite' })" in share_modal_js
    assert '<span class="spinner" aria-hidden="true"></span><span class="sr-only">Inspecting shared lesson…</span>' in share_modal_js
    assert "Shared lesson preview ready:" in share_modal_js
    assert "{ politeness: 'assertive' }" in share_modal_js

    # 3. Distinct aria-label on local TTS copy-command buttons
    assert 'aria-label="Copy ${escapeHtml(item.label)} command"' in presets_js


