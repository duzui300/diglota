"""Regression tests for Wave 2C accessibility polish.

Covers:
1. Navigation landmarks & widget ARIA (WCAG 2.2 SC 4.1.2, 1.3.1)
2. Heading hierarchy & accessible 30-day activity chart with patterns (WCAG 2.2 SC 1.1.1, 1.3.1, 1.4.1, 2.1.1)
3. Form labels, semantic groups, slider aria-valuetext & inline error links (WCAG 2.2 SC 1.3.1, 3.3.1, 3.3.2, 4.1.2)
"""

from __future__ import annotations

import os
import re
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
POPUP_CSS = ROOT / "packages" / "extension" / "popup.css"
OPTIONS_HTML = ROOT / "packages" / "extension" / "options.html"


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


def test_wave2c_static_html_contracts() -> None:
    index = INDEX_HTML.read_text(encoding="utf-8")
    assert '<nav class="tabs" aria-label="Primary">' in index
    assert 'role="tablist"' not in index
    assert 'role="tab"' not in index
    assert 'class="reader-progress" role="progressbar"' in index
    assert 'aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"' in index
    assert 'id="reader-progress-fill" aria-hidden="true"' in index
    assert 'role="combobox" aria-expanded="false"' in index

    popup = POPUP_HTML.read_text(encoding="utf-8")
    assert '<h1 class="brand-name">Diglota</h1>' in popup
    assert 'id="mode-chips" role="group" aria-label="Capture mode"' in popup
    assert 'role="tablist"' not in popup
    assert 'role="tab"' not in popup
    assert 'data-mode="page" aria-pressed="true"' in popup
    assert 'id="jobs-list" role="status"' not in popup
    assert 'id="jobs-list"' in popup
    assert 'id="live-polite"' in popup
    assert 'id="live-assertive"' in popup

    popup_css = POPUP_CSS.read_text(encoding="utf-8")
    assert "width: min(396px, 100vw);" in popup_css
    assert "@media (prefers-reduced-motion: reduce)" in popup_css

    options = OPTIONS_HTML.read_text(encoding="utf-8")
    assert '<label>Extension ID</label>' not in options
    assert 'id="ext-id-label"' in options
    assert 'id="ext-id" aria-labelledby="ext-id-label"' in options
    assert "<main>" in options and "</main>" in options
    assert ".btn:focus-visible" in options
    # Ensure every <label> in options.html has a for= attribute
    for m in re.finditer(r"<label\b([^>]*)>", options):
        assert 'for="' in m.group(1), f"Unassociated <label> in options.html: {m.group(0)}"


def test_wave2c_shared_helpers_unit_dom() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const { syncToggleGroup, setFieldError, clearFieldError } = await importLocal('packages/ui/static/js/lib/dom.js');
const { renderWeaveControlsHtml, bindWeaveControls } = await importLocal('packages/ui/static/js/lib/weave-controls.js');
const { renderJobCardHtml } = await importLocal('packages/ui/static/js/lib/job-card.js');

function makeEl(id = '', attrs = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const classes = new Set();
  const listeners = new Map();
  return {
    id,
    hidden: true,
    textContent: '',
    value: '',
    dataset: {},
    focused: 0,
    setAttribute(k, v) { attrMap.set(k, String(v)); },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    removeAttribute(k) { attrMap.delete(k); },
    classList: {
      toggle(cls, force) { force ? classes.add(cls) : classes.delete(cls); },
      contains(cls) { return classes.has(cls); },
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    removeEventListener(evt, fn) {
      const list = listeners.get(evt) || [];
      listeners.set(evt, list.filter((f) => f !== fn));
    },
    trigger(evt) {
      for (const fn of [...(listeners.get(evt) || [])]) fn();
    },
    focus() { this.focused += 1; },
  };
}

// 1. syncToggleGroup
const b1 = makeEl('b1');
const b2 = makeEl('b2');
syncToggleGroup([b1, b2], b2);
assert.equal(b1.classList.contains('active'), false);
assert.equal(b1.getAttribute('aria-pressed'), 'false');
assert.equal(b2.classList.contains('active'), true);
assert.equal(b2.getAttribute('aria-pressed'), 'true');

// 2. setFieldError / clearFieldError preserving existing aria-describedby
const field = makeEl('import-url', { 'aria-describedby': 'existing-hint' });
const errEl = makeEl('import-url-error');
setFieldError(field, errEl, 'Paste a URL first.');
assert.equal(field.getAttribute('aria-invalid'), 'true');
assert.equal(field.getAttribute('aria-describedby'), 'existing-hint import-url-error');
assert.equal(field.focused, 1);
assert.equal(errEl.hidden, false);
assert.equal(errEl.textContent, 'Paste a URL first.');

// Editing input clears error and preserves existing-hint
field.trigger('input');
assert.equal(field.getAttribute('aria-invalid'), null);
assert.equal(field.getAttribute('aria-describedby'), 'existing-hint');
assert.equal(errEl.hidden, true);
assert.equal(errEl.textContent, '');

// Field without pre-existing aria-describedby removes attribute completely on clear
const field2 = makeEl('share-paste');
const errEl2 = makeEl('share-paste-error');
setFieldError(field2, errEl2, 'Paste a lesson first.', { focus: false });
assert.equal(field2.getAttribute('aria-describedby'), 'share-paste-error');
assert.equal(field2.focused, 0);
clearFieldError(field2, errEl2);
assert.equal(field2.getAttribute('aria-describedby'), null);
assert.equal(field2.getAttribute('aria-invalid'), null);

// 3. renderWeaveControlsHtml: fieldsets, legends, aria-pressed, aria-valuetext
const opts = {
  default_level: 'B1',
  min_ratio: 0.15,
  max_ratio: 0.75,
  levels: [
    { code: 'auto', name: 'Auto', grammar: 'Adaptive', suggested_ratio: 0.35 },
    { code: 'B1', name: 'Intermediate', grammar: 'Core', suggested_ratio: 0.38 },
  ],
  amounts: [
    { label: 'Light', ratio: 0.25, note: 'Gentle' },
    { label: 'Balanced', ratio: 0.38, note: 'Default' },
  ],
  weaves: [
    { code: 'chunk', name: 'Mixed', blurb: 'Phrases', example: '**hola**' },
    { code: 'sentence', name: 'Whole', blurb: 'Full', example: '**hola mundo**' },
  ],
};
const html = renderWeaveControlsHtml(opts, { level: 'B1', ratio: 0.38, weave: 'chunk' }, { targetLabel: 'Spanish' });
assert.ok(html.includes('<fieldset class="field">'));
assert.ok(html.includes('<legend>What level should the Spanish be?</legend>'));
assert.ok(html.includes('<legend>How should the two languages mix?</legend>'));
assert.ok(html.includes('aria-valuetext="38%"'));
assert.ok(html.includes('data-level="B1" aria-pressed="true"'));
assert.ok(html.includes('data-level="auto" aria-pressed="false"'));
assert.ok(html.includes('id="amount-chips" role="group"'));
assert.ok(!/<label>/.test(html), 'No bare <label> tags should remain in weave-controls');

// 4. bindWeaveControls updates aria-valuetext & aria-pressed across all paths
const levelAuto = makeEl(); levelAuto.dataset = { level: 'auto' };
const levelB1 = makeEl(); levelB1.dataset = { level: 'B1' };
const amtLight = makeEl(); amtLight.dataset = { amount: '0.25' };
const amtBal = makeEl(); amtBal.dataset = { amount: '0.38' };
const weaveChunk = makeEl(); weaveChunk.dataset = { weave: 'chunk' };
const weaveSent = makeEl(); weaveSent.dataset = { weave: 'sentence' };
const ratioVal = makeEl('ratio-value');
const slider = makeEl('import-ratio', { 'aria-valuetext': '38%' });
slider.value = '38';
const rootEl = {
  querySelector(sel) {
    if (sel === '#ratio-value') return ratioVal;
    if (sel === '#import-ratio') return slider;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === '[data-level]') return [levelAuto, levelB1];
    if (sel === '[data-amount]') return [amtLight, amtBal];
    if (sel === '[data-weave]') return [weaveChunk, weaveSent];
    return [];
  },
};
const choice = { level: 'B1', ratio: 0.38, weave: 'chunk' };
bindWeaveControls(rootEl, opts, choice, {
  fetchPreview: async () => ({ description: 'Preview', ratio: 0.42 }),
});
await new Promise((r) => setTimeout(r, 10));
assert.equal(slider.getAttribute('aria-valuetext'), '42%');

amtLight.trigger('click');
assert.equal(slider.getAttribute('aria-valuetext'), '25%');
assert.equal(amtLight.getAttribute('aria-pressed'), 'true');
assert.equal(amtBal.getAttribute('aria-pressed'), 'false');

slider.value = '61';
slider.trigger('input');
assert.equal(slider.getAttribute('aria-valuetext'), '61%');
assert.equal(amtLight.getAttribute('aria-pressed'), 'false');

weaveSent.trigger('click');
assert.equal(weaveSent.getAttribute('aria-pressed'), 'true');
assert.equal(weaveChunk.getAttribute('aria-pressed'), 'false');

// 5. renderJobCardHtml progressbar
const runningCard = renderJobCardHtml({
  id: 'j1',
  title: 'Test Article',
  status: 'running',
  fraction: 0.63,
  step: 'Weaving',
  elapsed: 12,
});
assert.ok(runningCard.includes('role="progressbar"'));
assert.ok(runningCard.includes('aria-valuemin="0"'));
assert.ok(runningCard.includes('aria-valuemax="100"'));
assert.ok(runningCard.includes('aria-valuenow="63"'));
assert.ok(runningCard.includes('aria-label="Test Article progress"'));
assert.ok(runningCard.includes('aria-hidden="true"'));

console.log('wave2c unit dom checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Node unit tests failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "wave2c unit dom checks passed" in proc.stdout


def test_wave2c_browser_e2e() -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    chrome_path = shutil.which("google-chrome") or shutil.which("chromium") or "/usr/bin/google-chrome"
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome binary not available")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="diglota-wave2c-") as tmpdir:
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
                context = browser.new_context(viewport={"width": 1280, "height": 860})
                page = context.new_page()
                page_errors: list[str] = []
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))

                def assert_heading_hierarchy(label: str) -> None:
                    info = page.evaluate("""() => {
                        const isVisible = (el) => {
                            let cur = el;
                            while (cur && cur.nodeType === 1) {
                                if (cur.hidden) return false;
                                const st = getComputedStyle(cur);
                                if (st.display === 'none' || st.visibility === 'hidden') return false;
                                cur = cur.parentElement;
                            }
                            return true;
                        };
                        const hs = [...document.querySelectorAll('main#view h1, main#view h2, main#view h3, main#view h4, main#view h5, main#view h6')]
                            .filter(isVisible)
                            .map((h) => ({ level: Number(h.tagName[1]), text: h.textContent.trim().slice(0, 40) }));
                        return hs;
                    }""")
                    h1s = [h for h in info if h["level"] == 1]
                    assert len(h1s) == 1, f"[{label}] Expected exactly 1 h1, got {info}"
                    for prev, curr in zip(info, info[1:]):
                        assert curr["level"] <= prev["level"] + 1, (
                            f"[{label}] Skipped heading level from h{prev['level']} ({prev['text']}) "
                            f"to h{curr['level']} ({curr['text']}): {info}"
                        )

                # 1. Library view: primary nav, theme switch, filters, headings
                page.goto(f"{base_url}/#/library", wait_until="domcontentloaded")
                page.wait_for_selector("#view h1", timeout=15000)
                assert_heading_hierarchy("library-populated")

                nav_state = page.evaluate("""() => {
                    const nav = document.querySelector('nav.tabs');
                    const links = [...nav.querySelectorAll('a')];
                    return {
                        ariaLabel: nav.getAttribute('aria-label'),
                        role: nav.getAttribute('role'),
                        tabRoles: links.map((a) => a.getAttribute('role')),
                        currents: links.map((a) => [a.dataset.tab, a.getAttribute('aria-current')]),
                    };
                }""")
                assert nav_state["ariaLabel"] == "Primary"
                assert nav_state["role"] is None
                assert all(r is None for r in nav_state["tabRoles"])
                assert ["library", "page"] in nav_state["currents"]
                assert ["review", None] in nav_state["currents"]
                assert ["stats", None] in nav_state["currents"]

                # Theme switch aria-pressed sync
                assert page.locator('.theme-switch [data-theme-set="paper"]').get_attribute("aria-pressed") == "true"
                page.locator('.theme-switch [data-theme-set="night"]').click()
                assert page.locator('.theme-switch [data-theme-set="night"]').get_attribute("aria-pressed") == "true"
                assert page.locator('.theme-switch [data-theme-set="paper"]').get_attribute("aria-pressed") == "false"
                page.locator('.theme-switch [data-theme-set="paper"]').click()

                # Library filter toggle group aria-pressed sync
                page.locator('.filter-row [data-filter="finished"]').click()
                assert page.locator('.filter-row [data-filter="finished"]').get_attribute("aria-pressed") == "true"
                assert page.locator('.filter-row [data-filter="all"]').get_attribute("aria-pressed") == "false"
                assert_heading_hierarchy("library-filtered-empty")
                page.locator('.filter-row [data-filter="all"]').click()

                # 2. Palette combobox role and aria-expanded
                page.keyboard.press("Control+k")
                page.wait_for_selector("#palette", state="visible", timeout=5000)
                assert page.locator("#palette-input").get_attribute("role") == "combobox"
                assert page.locator("#palette-input").get_attribute("aria-expanded") == "true"
                page.locator("#palette-input").fill("zzzzzz-nonexistent-query")
                assert page.locator("#palette-input").get_attribute("aria-expanded") == "false"
                page.keyboard.press("Escape")
                page.wait_for_selector("#palette", state="hidden", timeout=5000)
                assert page.locator("#palette-input").get_attribute("aria-expanded") == "false"

                # 3. Import modal: fieldsets, slider aria-valuetext, inline errors
                page.locator("#btn-import").click()
                page.wait_for_selector("#import-ratio", timeout=5000)
                modal_check = page.evaluate("""() => {
                    const modal = document.getElementById('modal');
                    const orphanLabels = [...modal.querySelectorAll('label')].filter((l) => {
                        const f = l.getAttribute('for');
                        return !f && !l.querySelector('input, select, textarea');
                    });
                    const fieldsets = modal.querySelectorAll('fieldset.field > legend').length;
                    const slider = document.getElementById('import-ratio');
                    return {
                        orphanCount: orphanLabels.length,
                        fieldsets,
                        valuetext: slider.getAttribute('aria-valuetext'),
                    };
                }""")
                assert modal_check["orphanCount"] == 0
                assert modal_check["fieldsets"] >= 1
                assert modal_check["valuetext"] and modal_check["valuetext"].endswith("%")

                # Empty URL validation sets aria-invalid, aria-describedby, focus, and clears on input
                page.locator("#import-url").fill("")
                page.locator("#import-go").click()
                assert page.locator("#import-url").get_attribute("aria-invalid") == "true"
                assert "import-url-error" in (page.locator("#import-url").get_attribute("aria-describedby") or "")
                assert page.locator("#import-url-error").is_visible()
                assert page.evaluate("() => document.activeElement?.id") == "import-url"
                page.locator("#import-url").fill("https://example.com")
                assert page.locator("#import-url").get_attribute("aria-invalid") is None
                assert page.locator("#import-url-error").is_hidden()

                # Switch to paste mode and test #import-text inline error
                page.locator('#import-modes [data-way="paste"]').click()
                assert page.locator('#import-modes [data-way="paste"]').get_attribute("aria-pressed") == "true"
                page.locator("#import-go").click()
                assert page.locator("#import-text").get_attribute("aria-invalid") == "true"
                assert "import-text-error" in (page.locator("#import-text").get_attribute("aria-describedby") or "")
                page.locator("#import-text").fill("Hello world")
                assert page.locator("#import-text").get_attribute("aria-invalid") is None

                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)

                # Settings modal: zero orphan labels, fieldset legends, preset aria-pressed
                page.locator("#btn-settings").click()
                page.wait_for_selector("#settings-presets", timeout=5000)
                settings_orphans = page.evaluate("""() => {
                    const modal = document.getElementById('modal');
                    return [...modal.querySelectorAll('label')].filter((l) => {
                        const f = l.getAttribute('for');
                        return !f && !l.querySelector('input, select, textarea');
                    }).length;
                }""")
                assert settings_orphans == 0
                page.locator('#settings-presets [data-preset="ollama"]').click()
                assert page.locator('#settings-presets [data-preset="ollama"]').get_attribute("aria-pressed") == "true"
                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)

                # Shared lesson modal: inline error on #share-paste
                page.locator("#btn-open-share").click()
                page.wait_for_selector("#share-paste", timeout=5000)
                page.locator("#share-look").click()
                assert page.locator("#share-paste").get_attribute("aria-invalid") == "true"
                assert "share-paste-error" in (page.locator("#share-paste").get_attribute("aria-describedby") or "")
                assert page.evaluate("() => document.activeElement?.id") == "share-paste"
                page.locator("#share-paste").fill("# test")
                assert page.locator("#share-paste").get_attribute("aria-invalid") is None
                page.keyboard.press("Escape")
                page.wait_for_selector("#modal", state="hidden", timeout=5000)

                # 4. Reader view: headings (h1 -> h2 rail), reader-progress progressbar, save word
                page.locator(".shelf .card a.card-open").first.click()
                page.wait_for_selector("#prose .w", timeout=15000)
                assert_heading_hierarchy("reader-article")
                assert page.locator(".reader-progress").get_attribute("role") == "progressbar"
                assert page.locator(".reader-progress").get_attribute("aria-valuemin") == "0"
                assert page.locator(".reader-progress").get_attribute("aria-valuemax") == "100"
                val_now = page.locator(".reader-progress").get_attribute("aria-valuenow")
                assert val_now is not None and val_now.isdigit()

                # Save a word so Review & Saved words are populated and Stats has activity
                page.evaluate("""() => {
                    const pool = Array.from(document.querySelectorAll('#prose .es.bold .w'));
                    const pick = pool.find((el) => (el.dataset.word || '').length >= 4) || pool[0];
                    if (pick) pick.click();
                }""")
                page.wait_for_selector("#pop-save", timeout=5000)
                page.locator("#pop-save").click()
                page.wait_for_timeout(150)
                page.keyboard.press("Escape")

                # Mark article finished to generate reading activity for stats chart
                page.locator("#btn-done").click()
                page.wait_for_timeout(150)

                # Reader error state heading
                page.goto(f"{base_url}/#/read/does-not-exist-slug", wait_until="domcontentloaded")
                page.wait_for_selector("#view .empty h1", timeout=10000)
                assert_heading_hierarchy("reader-error")

                # 5. Review view: sub-tabs nav landmark, headings, cloze-answer label, produce mode
                page.goto(f"{base_url}/#/review", wait_until="domcontentloaded")
                page.wait_for_selector("#review-reveal", timeout=10000)
                assert_heading_hierarchy("review-active")
                sub_nav = page.evaluate("""() => {
                    const nav = document.querySelector('nav.sub-tabs');
                    return {
                        role: nav.getAttribute('role'),
                        label: nav.getAttribute('aria-label'),
                        reviewCurrent: nav.querySelector('a[href="#/review"]').getAttribute('aria-current'),
                        cardsCurrent: nav.querySelector('a[href="#/cards"]').getAttribute('aria-current'),
                    };
                }""")
                assert sub_nav == {
                    "role": None,
                    "label": "Study views",
                    "reviewCurrent": "page",
                    "cardsCurrent": None,
                }

                # Switch to Produce mode and verify #cloze-answer label
                page.locator('[data-mode="produce"]').click()
                page.wait_for_selector("#cloze-answer", timeout=5000)
                assert page.locator('[data-mode="produce"]').get_attribute("aria-pressed") == "true"
                assert page.locator('label[for="cloze-answer"]').count() == 1

                # Complete review to verify Summary headings (h1 -> h2 -> h3)
                page.locator("#review-reveal").click()
                page.wait_for_selector('#card-grades button[data-rating="good"]', timeout=5000)
                page.locator('#card-grades button[data-rating="good"]').click()
                page.wait_for_selector(".review-summary h2", timeout=5000)
                assert_heading_hierarchy("review-summary")

                # Empty review state heading
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector("#view .empty h1", timeout=10000)
                assert_heading_hierarchy("review-empty")

                # 6. Saved words view: #cards-search label, stage aria-pressed, headings
                page.goto(f"{base_url}/#/cards", wait_until="domcontentloaded")
                page.wait_for_selector("#cards-search", timeout=10000)
                assert_heading_hierarchy("cards")
                assert page.locator('label[for="cards-search"]').count() == 1
                assert page.locator('#cards-stages [data-stage="all"]').get_attribute("aria-pressed") == "true"

                # 7. Progress view: headings, #activity-chart role=img + table + stripe pattern across themes
                page.goto(f"{base_url}/#/stats", wait_until="domcontentloaded")
                page.wait_for_selector("#activity-chart", timeout=10000)
                assert_heading_hierarchy("stats")

                chart_info = page.evaluate("""() => {
                    const chart = document.getElementById('activity-chart');
                    const details = document.querySelector('.chart-data-details');
                    const table = details?.querySelector('table');
                    const segReview = document.querySelector('.legend-dot.seg-review');
                    return {
                        role: chart?.getAttribute('role'),
                        ariaLabel: chart?.getAttribute('aria-label'),
                        hiddenCols: chart?.querySelectorAll('.col[aria-hidden="true"]').length || 0,
                        hasCaption: Boolean(table?.querySelector('caption')),
                        colHeaders: [...(table?.querySelectorAll('thead th[scope="col"]') || [])].map((th) => th.textContent.trim()),
                        rowHeaders: table?.querySelectorAll('tbody th[scope="row"]').length || 0,
                        stripeBg: segReview ? getComputedStyle(segReview).backgroundImage : '',
                    };
                }""")
                assert chart_info["role"] == "img"
                assert chart_info["ariaLabel"] and "30-day activity chart" in chart_info["ariaLabel"]
                assert chart_info["hiddenCols"] > 0
                assert chart_info["hasCaption"] is True
                assert chart_info["colHeaders"] == ["Date", "Reading sessions", "Card reviews", "Total"]
                assert chart_info["rowHeaders"] > 0
                assert "repeating-linear-gradient" in chart_info["stripeBg"]

                # Keyboard expand the <details> table
                page.locator(".chart-data-details summary").focus()
                page.keyboard.press("Enter")
                assert page.locator(".chart-data-details").get_attribute("open") is not None
                assert page.locator(".chart-data-table").is_visible()

                # Verify stripe pattern remains present across Sepia and Night themes
                for theme in ("sepia", "night", "paper"):
                    page.locator(f'.theme-switch [data-theme-set="{theme}"]').click()
                    bg = page.evaluate("() => getComputedStyle(document.querySelector('.legend-dot.seg-review')).backgroundImage")
                    assert "repeating-linear-gradient" in bg, f"Missing stripe pattern in {theme} theme: {bg}"

                assert not page_errors, f"Uncaught page errors: {page_errors}"
                browser.close()
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()


def test_wave6c_extension_popup_360px_layout_and_options_a11y_in_chromium() -> None:
    node = _require_node()
    chrome_path = shutil.which("google-chrome") or shutil.which("chromium") or "/usr/bin/google-chrome"
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome binary not available")

    script = r"""
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

const extDir = path.resolve('packages/extension');
const chromePath = process.env.CHROME_PATH;
const mime = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
};

function findFreePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.unref();
    s.on('error', reject);
    s.listen(0, '127.0.0.1', () => {
      const p = s.address().port;
      s.close(() => resolve(p));
    });
  });
}

async function waitForHttp(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return res;
    } catch {}
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

const server = http.createServer((req, res) => {
  const rel = (req.url || '/').split('?')[0].replace(/^\/+/, '') || 'popup.html';
  const filePath = path.join(extDir, rel);
  if (!filePath.startsWith(extDir) || !fs.existsSync(filePath)) {
    res.writeHead(404);
    res.end('Not found');
    return;
  }
  const ext = path.extname(filePath);
  res.writeHead(200, { 'Content-Type': mime[ext] || 'application/octet-stream' });
  fs.createReadStream(filePath).pipe(res);
});

const httpPort = await findFreePort();
const cdpPort = await findFreePort();
const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'diglota-ext-360-'));

await new Promise((resolve) => server.listen(httpPort, '127.0.0.1', resolve));

const chrome = spawn(
  chromePath,
  [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    `--remote-debugging-port=${cdpPort}`,
    `--user-data-dir=${userDataDir}`,
    'about:blank',
  ],
  { stdio: 'ignore' },
);

try {
  const listRes = await waitForHttp(`http://127.0.0.1:${cdpPort}/json/list`);
  const targets = await listRes.json();
  const pageTarget = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  assert.ok(pageTarget, 'Expected a CDP page target');

  const ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });

  let seq = 0;
  const pending = new Map();
  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(String(event.data));
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || 'Eval failed');
    return r.result?.value;
  };

  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {
    width: 360,
    height: 540,
    deviceScaleFactor: 1,
    mobile: false,
  });

  // 1. Popup layout at 360x540
  await send('Page.navigate', { url: `http://127.0.0.1:${httpPort}/popup.html` });
  await new Promise((r) => setTimeout(r, 350));

  for (const statusLabel of ['Connecting…', 'Origin refused', 'EN → ES · desktop']) {
    const metrics = await evaluate(`(() => {
      const st = document.getElementById('status-text');
      if (st) st.textContent = ${JSON.stringify(statusLabel)};
      const btn = document.getElementById('btn-options');
      const themeBtn = document.getElementById('btn-theme');
      const rect = btn.getBoundingClientRect();
      const themeRect = themeBtn.getBoundingClientRect();
      return {
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
        btnRight: rect.right,
        btnWidth: rect.width,
        themeRight: themeRect.right,
        jobsListRole: document.getElementById('jobs-list')?.getAttribute('role'),
      };
    })()`);
    assert.ok(
      metrics.scrollWidth <= metrics.clientWidth,
      `[${statusLabel}] Horizontal overflow at 360px: scrollWidth=${metrics.scrollWidth} > clientWidth=${metrics.clientWidth}`,
    );
    assert.ok(
      metrics.btnWidth > 0 && metrics.btnRight <= 360.5,
      `[${statusLabel}] #btn-options clipped at 360px: right=${metrics.btnRight}, width=${metrics.btnWidth}`,
    );
    assert.ok(metrics.themeRight <= 360.5, `[${statusLabel}] #btn-theme clipped: right=${metrics.themeRight}`);
    assert.equal(metrics.jobsListRole, null, '#jobs-list must not have role="status"');
  }

  // 2. Reduced motion stops .spinner animation
  await send('Emulation.setEmulatedMedia', {
    features: [{ name: 'prefers-reduced-motion', value: 'reduce' }],
  });
  const spinnerAnim = await evaluate(`(() => {
    const el = document.querySelector('.spinner');
    return el ? getComputedStyle(el).animationName : '';
  })()`);
  assert.equal(spinnerAnim, 'none', `Expected .spinner animationName=none under reduced motion, got ${spinnerAnim}`);

  // 3. options.html has <main> landmark wrapping both cards
  await send('Page.navigate', { url: `http://127.0.0.1:${httpPort}/options.html` });
  await new Promise((r) => setTimeout(r, 250));
  const optionsInfo = await evaluate(`(() => {
    const main = document.querySelector('.wrap > main');
    return {
      hasMain: Boolean(main),
      cardsInMain: main ? main.querySelectorAll(':scope > section.card').length : 0,
    };
  })()`);
  assert.equal(optionsInfo.hasMain, true, 'options.html must have <main> inside .wrap');
  assert.equal(optionsInfo.cardsInMain, 2, 'options.html <main> must wrap both section.card elements');

  ws.close();
  console.log('wave6c chromium 360px layout + a11y checks passed');
} finally {
  const exited = new Promise((r) => chrome.once('exit', r));
  chrome.kill('SIGTERM');
  await Promise.race([exited, new Promise((r) => setTimeout(r, 2000))]);
  server.close();
  try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
}
"""
    env = os.environ.copy()
    env["CHROME_PATH"] = chrome_path
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Wave 6C Chromium layout checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave6c chromium 360px layout + a11y checks passed" in proc.stdout

