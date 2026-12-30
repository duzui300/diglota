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
from itertools import pairwise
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
    # Chrome popup intrinsic sizing resolves 100vw against its 250px default
    # viewport, so a viewport-relative width would shrink the real popup.
    assert "width: 396px;" in popup_css
    assert "width: min(396px, 100vw);" not in popup_css
    vendor_components_css = (ROOT / "packages" / "extension" / "vendor" / "components.css").read_text(encoding="utf-8")
    assert "@media (prefers-reduced-motion: reduce)" in vendor_components_css

    options = OPTIONS_HTML.read_text(encoding="utf-8")
    assert '<label>Extension ID</label>' not in options
    assert 'id="ext-id-label"' in options
    assert 'id="ext-id"' in options
    assert 'id="ext-id" aria-labelledby=' not in options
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
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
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
                    for prev, curr in pairwise(info):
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
                page.wait_for_function(
                    "() => document.getElementById('pop-save')?.textContent?.trim() === 'Saved'",
                    timeout=5000,
                )
                page.keyboard.press("Escape")

                # Mark article finished to generate reading activity for stats chart
                page.locator("#btn-done").click()
                page.wait_for_function(
                    "() => document.getElementById('btn-done')?.textContent?.trim() === 'Finished'",
                    timeout=5000,
                )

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

  // 3. options.html has <main> landmark wrapping all cards
  await send('Page.navigate', { url: `http://127.0.0.1:${httpPort}/options.html` });
  await new Promise((r) => setTimeout(r, 250));
  const optionsInfo = await evaluate(`(() => {
    const main = document.querySelector('.wrap > main');
    return {
      hasMain: Boolean(main),
      cardsInMain: main ? main.querySelectorAll(':scope > section.card').length : 0,
      totalCards: document.querySelectorAll('section.card').length,
    };
  })()`);
  assert.equal(optionsInfo.hasMain, true, 'options.html must have <main> inside .wrap');
  assert.equal(optionsInfo.cardsInMain, 3, 'options.html <main> must wrap all section.card elements');
  assert.equal(optionsInfo.cardsInMain, optionsInfo.totalCards, 'all section.card elements must live inside <main>');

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
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 6C Chromium layout checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave6c chromium 360px layout + a11y checks passed" in proc.stdout


def test_wave7a4_css_and_dom_contracts() -> None:
    style_css = (ROOT / "packages" / "ui" / "static" / "style.css").read_text(encoding="utf-8")
    tokens_css = (ROOT / "packages" / "ui" / "static" / "tokens.css").read_text(encoding="utf-8")
    dom_js = (ROOT / "packages" / "ui" / "static" / "js" / "lib" / "dom.js").read_text(encoding="utf-8")
    review_js = (ROOT / "packages" / "ui" / "static" / "js" / "views" / "review.js").read_text(encoding="utf-8")

    # 1. Saved Words armed delete feedback & focus recovery contracts
    assert "Confirm remove" in review_js
    assert "announce(" in review_js
    assert "visibleCards()" in review_js
    assert "#cards-prev" in review_js
    assert "#cards-search" in review_js

    # 2. Inline target size & armed button layout rules
    assert re.search(r"\.btn-link\s*\{[^}]*min-height:\s*28px", style_css)
    assert re.search(r"\.card-source\s*\{[^}]*min-height:\s*28px", style_css)
    assert re.search(r"\.deck-source\s*\{[^}]*min-height:\s*28px", style_css)
    assert re.search(r"\.deck-from a\s*\{[^}]*text-overflow:\s*ellipsis", style_css)
    assert re.search(r"\.toggle\s*\{[^}]*min-height:\s*28px", style_css)
    assert re.search(r"\.toggle input\s*\{[^}]*width:\s*24px[^}]*height:\s*24px", style_css)
    assert ".deck-row .icon-btn[data-drop-card][data-armed=\"1\"]" in style_css
    assert "minmax(70px, auto)" in style_css

    # 3. Primary button kbd contrast rules
    assert ".btn.primary .kbd" in style_css
    assert "#review-reveal > kbd" in style_css
    assert ".btn.primary:hover .kbd" in style_css

    # 4. Toast contrast tokens & no low-opacity transitions
    for token in ("--toast-bg:", "--toast-fg:", "--toast-err-bg:", "--toast-err-fg:", "--toast-ok-bg:", "--toast-ok-fg:"):
        assert tokens_css.count(token) >= 3, f"Expected {token} in all 3 themes (Paper, Sepia, Night)"
    assert ".toast.err { background: var(--toast-err-bg); color: var(--toast-err-fg); }" in style_css
    assert ".toast.ok { background: var(--toast-ok-bg); color: var(--toast-ok-fg); }" in style_css
    rise_match = re.search(r"@keyframes\s+rise\s*\{([^}]*)\}", style_css)
    assert rise_match, "Expected @keyframes rise in style.css"
    assert "opacity" not in rise_match.group(1), "@keyframes rise must not animate opacity"
    assert "el.style.opacity = '0'" not in dom_js, "toast() must not fade out through low opacity"

    # 5. Focus-ring rules use --focus-line instead of outline: none or --accent-soft
    assert re.search(
        r"\.deck-edit-field input:focus\s*\{[^}]*outline:\s*2px solid var\(--focus-line\)",
        style_css,
    )
    assert re.search(
        r"\.dropzone:focus-visible\s*\{[^}]*outline:\s*2px solid var\(--focus-line\)",
        style_css,
    )
    assert re.search(
        r"\.palette-input:focus[^{]*\{[^}]*outline:\s*2px solid var\(--focus-line\)",
        style_css,
    )
    assert not re.search(r"\.dropzone:focus-visible[^{]*\{[^}]*outline:\s*none", style_css)
    assert not re.search(r"\.palette-input:focus[^{]*\{[^}]*outline:\s*none", style_css)
    assert "outline: 2px solid var(--accent-soft)" not in style_css


def test_wave7a4_saved_words_targets_contrast_and_focus_in_chromium() -> None:
    node = _require_node()
    chrome_path = (
        shutil.which("google-chrome")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
        or "/usr/bin/google-chrome"
    )
    if not Path(chrome_path).exists():
        pytest.skip("Headless Chrome/Chromium binary not available")

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="diglota-wave7a4-") as tmpdir:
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

            script = r"""
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

const baseUrl = process.env.BASE_URL;
const chromePath = process.env.CHROME_PATH;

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

// Seed 3 saved words via the API so both Review and Saved Words are populated
const articlesRes = await fetch(`${baseUrl}/api/articles`);
const articlesData = await articlesRes.json();
const firstSlug = articlesData.articles?.[0]?.slug || articlesData.items?.[0]?.slug || 'sample-lesson';
for (const [term, gloss] of [
  ['ventana', 'window'],
  ['camino', 'path'],
  ['puente', 'bridge'],
]) {
  const res = await fetch(`${baseUrl}/api/word/save`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      term,
      gloss,
      context: `El ${term} está cerca.`,
      article_slug: firstSlug,
    }),
  });
  assert.ok(res.ok, `Failed to seed word ${term}: ${res.status}`);
}

const cdpPort = await findFreePort();
const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'diglota-wave7a4-'));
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
    if (r.exceptionDetails) {
      throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || 'Eval failed');
    }
    return r.result?.value;
  };
  const waitForSelector = async (sel, timeoutMs = 10000) => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const ok = await evaluate(`Boolean(document.querySelector(${JSON.stringify(sel)}))`);
      if (ok) return;
      await new Promise((r) => setTimeout(r, 80));
    }
    throw new Error(`Timed out waiting for selector ${sel}`);
  };

  await send('Page.enable');
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1280,
    height: 860,
    deviceScaleFactor: 1,
    mobile: false,
  });

  // 1. Review view: #review-reveal > kbd contrast & inline targets across Paper, Sepia, Night
  await send('Page.navigate', { url: `${baseUrl}/#/review` });
  await waitForSelector('#review-reveal > kbd');

  const contrastAndTargets = await evaluate(`(() => {
    const ctx = document.createElement('canvas').getContext('2d');
    const toRgb = (cssColor) => {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = '#000';
      ctx.fillStyle = cssColor;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
      return [r / 255, g / 255, b / 255];
    };
    const lum = ([r, g, b]) => {
      const lin = (c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
      return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    };
    const ratio = (c1, c2) => {
      const l1 = lum(toRgb(c1));
      const l2 = lum(toRgb(c2));
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    };

    const results = {};
    for (const theme of ['paper', 'sepia', 'night']) {
      if (theme === 'paper') document.documentElement.removeAttribute('data-theme');
      else document.documentElement.setAttribute('data-theme', theme);

      const kbd = document.querySelector('#review-reveal > kbd');
      const kbdStyle = getComputedStyle(kbd);
      const kbdRatio = ratio(kbdStyle.color, kbdStyle.backgroundColor);

      const toastsHost = document.getElementById('toasts');
      const toastRatios = {};
      for (const kind of ['', 'err', 'ok']) {
        const el = document.createElement('div');
        el.className = ('toast ' + kind).trim();
        el.textContent = 'Sample toast';
        toastsHost.appendChild(el);
        const st = getComputedStyle(el);
        toastRatios[kind || 'default'] = {
          ratio: ratio(st.color, st.backgroundColor),
          opacity: st.opacity,
        };
        el.remove();
      }
      results[theme] = { kbdRatio, toastRatios };
    }
    document.documentElement.removeAttribute('data-theme');

    const cardSourceRect = document.querySelector('.card-source')?.getBoundingClientRect();
    const autoAudioRect = document.getElementById('review-auto-audio')?.getBoundingClientRect();
    const autoAudioLabelRect = document.querySelector('label.toggle.review-auto-audio')?.getBoundingClientRect();
    return {
      results,
      cardSourceHeight: cardSourceRect?.height || 0,
      autoAudioWidth: autoAudioRect?.width || 0,
      autoAudioHeight: autoAudioRect?.height || 0,
      autoAudioLabelHeight: autoAudioLabelRect?.height || 0,
    };
  })()`);

  for (const theme of ['paper', 'sepia', 'night']) {
    const t = contrastAndTargets.results[theme];
    assert.ok(t.kbdRatio >= 4.5, `[${theme}] #review-reveal > kbd contrast ${t.kbdRatio.toFixed(2)} < 4.5`);
    for (const [kind, info] of Object.entries(t.toastRatios)) {
      assert.ok(info.ratio >= 4.5, `[${theme}] .toast.${kind} contrast ${info.ratio.toFixed(2)} < 4.5`);
      assert.equal(info.opacity, '1', `[${theme}] .toast.${kind} opacity should be 1, got ${info.opacity}`);
    }
  }
  assert.ok(contrastAndTargets.cardSourceHeight >= 24, `card-source height ${contrastAndTargets.cardSourceHeight} < 24`);
  assert.ok(contrastAndTargets.autoAudioWidth >= 24 && contrastAndTargets.autoAudioHeight >= 24,
    `#review-auto-audio target ${contrastAndTargets.autoAudioWidth}x${contrastAndTargets.autoAudioHeight} < 24x24`);
  assert.ok(contrastAndTargets.autoAudioLabelHeight >= 28, `toggle label height ${contrastAndTargets.autoAudioLabelHeight} < 28`);

  // 2. Focus rings: palette input, settings checkbox, dropzone
  await evaluate(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }))`);
  await waitForSelector('#palette:not([hidden]) #palette-input');
  const paletteFocus = await evaluate(`(() => {
    const input = document.getElementById('palette-input');
    input.focus();
    const st = getComputedStyle(input);
    return { outlineStyle: st.outlineStyle, outlineWidth: st.outlineWidth };
  })()`);
  assert.notEqual(paletteFocus.outlineStyle, 'none', 'palette-input:focus must have visible outline');
  assert.equal(paletteFocus.outlineWidth, '2px');
  await evaluate(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);

  await evaluate(`document.getElementById('btn-settings')?.click()`);
  await waitForSelector('#set-shortcuts-enabled');
  const settingsToggle = await evaluate(`(() => {
    const r = document.getElementById('set-shortcuts-enabled').getBoundingClientRect();
    return { w: r.width, h: r.height };
  })()`);
  assert.ok(settingsToggle.w >= 24 && settingsToggle.h >= 24, `#set-shortcuts-enabled ${settingsToggle.w}x${settingsToggle.h} < 24x24`);
  await evaluate(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);

  // 3. Saved Words view: targets, armed delete feedback, disarm, inline edit focus ring, post-delete focus recovery
  await send('Page.navigate', { url: `${baseUrl}/#/cards` });
  await waitForSelector('[data-drop-card]');

  const deckMetrics = await evaluate(`(() => {
    const btnLink = document.querySelector('.deck-word .btn-link')?.getBoundingClientRect();
    const deckSource = document.querySelector('.deck-source');
    const deckSourceRect = deckSource?.getBoundingClientRect();
    const deckSourceStyle = deckSource ? getComputedStyle(deckSource) : null;
    return {
      btnLinkHeight: btnLink?.height || 0,
      deckSourceHeight: deckSourceRect?.height || 0,
      deckSourceOverflow: deckSourceStyle?.textOverflow || '',
    };
  })()`);
  assert.ok(deckMetrics.btnLinkHeight >= 24, `.btn-link height ${deckMetrics.btnLinkHeight} < 24`);
  assert.ok(deckMetrics.deckSourceHeight >= 24, `.deck-source height ${deckMetrics.deckSourceHeight} < 24`);
  assert.equal(deckMetrics.deckSourceOverflow, 'ellipsis', '.deck-source must preserve ellipsis truncation');

  // Check inline edit focus ring
  await evaluate(`document.querySelector('[data-edit-card]').click()`);
  await waitForSelector('.deck-edit-field input');
  const editFocus = await evaluate(`(() => {
    const inp = document.querySelector('.deck-edit-field input');
    inp.focus();
    const st = getComputedStyle(inp);
    return { outlineStyle: st.outlineStyle, outlineWidth: st.outlineWidth };
  })()`);
  assert.notEqual(editFocus.outlineStyle, 'none', '.deck-edit-field input:focus must have visible outline');
  assert.equal(editFocus.outlineWidth, '2px');
  await evaluate(`document.querySelector('[data-edit-cancel]').click()`);
  await waitForSelector('[data-drop-card]');

  // First click arms removal: updates text, aria-label, announces, and does not clip
  const armedState = await evaluate(`(async () => {
    const btn = document.querySelector('[data-drop-card]');
    const row = btn.closest('.deck-row');
    const term = row.querySelector('.btn-link')?.textContent.trim();
    btn.click();
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      const live = document.getElementById('live-polite')?.textContent.trim() || '';
      if (live.includes('Confirm remove')) break;
      await new Promise((r) => setTimeout(r, 40));
    }
    const btnRect = btn.getBoundingClientRect();
    const rowRect = row.getBoundingClientRect();
    return {
      term,
      armed: btn.dataset.armed,
      hasDanger: btn.classList.contains('danger'),
      text: btn.textContent.trim(),
      ariaLabel: btn.getAttribute('aria-label'),
      liveText: document.getElementById('live-polite')?.textContent.trim() || '',
      clipped: btn.scrollWidth > btn.clientWidth + 1 || btnRect.right > rowRect.right + 1,
    };
  })()`);
  assert.equal(armedState.armed, '1');
  assert.equal(armedState.hasDanger, true);
  assert.equal(armedState.text, 'Confirm remove');
  assert.equal(armedState.ariaLabel, `Confirm remove ${armedState.term}`);
  assert.ok(armedState.liveText.includes(`Confirm remove ${armedState.term}`), `Expected live announcement, got: ${armedState.liveText}`);
  assert.equal(armedState.clipped, false, 'Armed Confirm remove button must not clip');

  // Confirm delete on first row -> focus moves to next row's [data-drop-card]
  const afterDeleteFirst = await evaluate(`(async () => {
    const btnsBefore = [...document.querySelectorAll('[data-drop-card]')];
    const secondId = btnsBefore[1].dataset.dropCard;
    btnsBefore[0].click();
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      if (document.querySelectorAll('[data-drop-card]').length === 2) break;
      await new Promise((r) => setTimeout(r, 40));
    }
    return {
      remaining: document.querySelectorAll('[data-drop-card]').length,
      activeDropId: document.activeElement?.dataset?.dropCard || null,
      expectedId: secondId,
    };
  })()`);
  assert.equal(afterDeleteFirst.remaining, 2);
  assert.equal(afterDeleteFirst.activeDropId, afterDeleteFirst.expectedId, 'Focus should move to next row after deleting first row');

  // Confirm delete on last row -> focus moves to previous row's [data-drop-card]
  const afterDeleteLast = await evaluate(`(async () => {
    const btns = [...document.querySelectorAll('[data-drop-card]')];
    const firstId = btns[0].dataset.dropCard;
    btns[1].click(); // arm
    btns[1].click(); // confirm
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      if (document.querySelectorAll('[data-drop-card]').length === 1) break;
      await new Promise((r) => setTimeout(r, 40));
    }
    return {
      remaining: document.querySelectorAll('[data-drop-card]').length,
      activeDropId: document.activeElement?.dataset?.dropCard || null,
      expectedId: firstId,
    };
  })()`);
  assert.equal(afterDeleteLast.remaining, 1);
  assert.equal(afterDeleteLast.activeDropId, afterDeleteLast.expectedId, 'Focus should move to previous row after deleting last row');

  // Confirm delete on final remaining row -> focus moves to #cards-search
  const afterDeleteFinal = await evaluate(`(async () => {
    const btn = document.querySelector('[data-drop-card]');
    btn.click(); // arm
    btn.click(); // confirm
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      if (document.querySelectorAll('[data-drop-card]').length === 0) break;
      await new Promise((r) => setTimeout(r, 40));
    }
    return {
      remaining: document.querySelectorAll('[data-drop-card]').length,
      activeId: document.activeElement?.id || null,
    };
  })()`);
  assert.equal(afterDeleteFinal.remaining, 0);
  assert.equal(afterDeleteFinal.activeId, 'cards-search', 'Focus should fall back to #cards-search when no rows remain');

  ws.close();
  console.log('wave7a4 chromium a11y checks passed');
} finally {
  const exited = new Promise((r) => chrome.once('exit', r));
  chrome.kill('SIGTERM');
  await Promise.race([exited, new Promise((r) => setTimeout(r, 2000))]);
  try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
}
"""
            node_env = os.environ.copy()
            node_env["CHROME_PATH"] = chrome_path
            node_env["BASE_URL"] = base_url
            proc = subprocess.run(
                [node, "--input-type=module", "-e", script],
                cwd=ROOT,
                env=node_env,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert proc.returncode == 0, f"Wave 7A-4 Chromium checks failed:\n{proc.stdout}\n{proc.stderr}"
            assert "wave7a4 chromium a11y checks passed" in proc.stdout
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()


def test_wave16b_import_modal_live_feedback_focus_and_chapter_errors() -> None:
    import_modal_src = (ROOT / "packages" / "ui" / "static" / "js" / "modals" / "import-modal.js").read_text(encoding="utf-8")
    import_preflight_src = (ROOT / "packages" / "ui" / "static" / "js" / "modals" / "import-preflight.js").read_text(encoding="utf-8")
    import_file_src = (ROOT / "packages" / "ui" / "static" / "js" / "modals" / "import-file.js").read_text(encoding="utf-8")

    # 1. Live regions on #import-file-status and #import-chapter-preview; role-free #import-diglot-callout
    assert re.search(r'id="import-file-status"[^>]*role="status"[^>]*aria-live="polite"', import_modal_src)
    assert re.search(r'id="import-chapter-preview"[^>]*role="status"[^>]*aria-live="polite"', import_modal_src)
    assert re.search(r'id="import-chapter"[^>]*aria-describedby="import-chapter-preview"', import_modal_src)
    callout_line = next(ln for ln in import_modal_src.splitlines() if 'id="import-diglot-callout"' in ln)
    assert 'role="status"' not in callout_line and 'role="alert"' not in callout_line

    # 2. Every .spinner span across import modal modules carries aria-hidden="true"
    for name, src in (
        ("import-modal.js", import_modal_src),
        ("import-preflight.js", import_preflight_src),
        ("import-file.js", import_file_src),
    ):
        spinners = re.findall(r'<span\b[^>]*class="[^"]*\bspinner\b[^"]*"[^>]*>', src)
        assert spinners, f"Expected .spinner spans in {name}"
        for span in spinners:
            assert 'aria-hidden="true"' in span, f"Missing aria-hidden on spinner in {name}: {span}"

    # 3. announce() calls in preflight loading/result, pair switch, and diglot callout
    assert "announce(" in import_modal_src
    assert "announce('Inspecting article" in import_preflight_src
    assert "announce(" in import_file_src

    # 4. Node unit DOM verification for preflight announce, pair-switch focus restoration, and chapter error ARIA links
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

function makeEl(tag = 'div', { id = '', attrs = {} } = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const listeners = new Map();
  const classes = new Set();
  const el = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    dataset: {},
    focusedCount: 0,
    setAttribute(k, v) { attrMap.set(k, String(v)); },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    removeAttribute(k) { attrMap.delete(k); },
    hasAttribute(k) { return attrMap.has(k); },
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      toggle(c, f) { f ? classes.add(c) : classes.delete(c); },
      contains(c) { return classes.has(c); },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      listeners.set(type, (listeners.get(type) || []).filter((f) => f !== fn));
    },
    dispatchEvent(evt) {
      for (const fn of [...(listeners.get(evt.type) || [])]) fn(evt);
      return true;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {
      this.focusedCount += 1;
      globalThis.document.activeElement = this;
    },
  };
  return el;
}

const byId = new Map();
const body = makeEl('body');
const livePolite = makeEl('div', {
  id: 'live-polite',
  attrs: { role: 'status', 'aria-live': 'polite', 'aria-atomic': 'true' },
});
const liveAssertive = makeEl('div', {
  id: 'live-assertive',
  attrs: { role: 'alert', 'aria-live': 'assertive', 'aria-atomic': 'true' },
});
const linkPreflight = makeEl('div', { id: 'import-link-preflight' });
const pairSelect = makeEl('select', { id: 'import-pair-select' });
pairSelect.value = 'en-es';
const chapterField = makeEl('div', { id: 'import-chapter-field' });
const chapterSelect = makeEl('select', { id: 'import-chapter', attrs: { 'aria-describedby': 'import-chapter-preview' } });
const chapterPreview = makeEl('p', { id: 'import-chapter-preview' });
const fileStatus = makeEl('div', { id: 'import-file-status' });
const dropzone = makeEl('div', { id: 'import-dropzone', attrs: { role: 'button' } });
const fileInput = makeEl('input', { id: 'import-file-input' });
const diglotCallout = makeEl('div', { id: 'import-diglot-callout' });
const fileError = makeEl('p', { id: 'import-file-error' });
const titleInput = makeEl('input', { id: 'import-title' });

for (const el of [
  livePolite, liveAssertive, linkPreflight, pairSelect, chapterField,
  chapterSelect, chapterPreview, fileStatus, dropzone, fileInput, diglotCallout,
  fileError, titleInput,
]) {
  byId.set(el.id, el);
}

let preflightSwitchBtn = null;
Object.defineProperty(linkPreflight, 'innerHTML', {
  get() { return this._html || ''; },
  set(val) {
    this._html = String(val);
    const m = this._html.match(/data-preflight-switch-pair="([^"]+)"/);
    preflightSwitchBtn = m ? makeEl('button') : null;
    if (preflightSwitchBtn) preflightSwitchBtn.dataset.preflightSwitchPair = m[1];
  },
});
linkPreflight.querySelector = (sel) => (sel === '[data-preflight-switch-pair]' ? preflightSwitchBtn : null);

globalThis.document = {
  body,
  activeElement: body,
  documentElement: { dataset: {}, style: { setProperty() {} } },
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
  querySelectorAll: () => [],
  createElement: (tag) => makeEl(tag),
};
globalThis.localStorage = { getItem: () => null, setItem() {} };

const { hydrateLanguage } = await importLocal('packages/ui/static/js/lib/language.js');
hydrateLanguage({
  active: 'en-es',
  pairs: [
    { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
    { id: 'ja-ko', base: { code: 'ja', name: 'Japanese' }, target: { code: 'ko', name: 'Korean' } },
  ],
});

const { renderPreflightResult } = await importLocal('packages/ui/static/js/modals/import-preflight.js');
const { createFileImportController } = await importLocal('packages/ui/static/js/modals/import-file.js');

// A. renderPreflightResult announces ready summary + mismatch, invokes onSwitchPair on click, and respects silent: true
const switchedPairs = [];
renderPreflightResult('link', {
  title: 'Tokyo Essay',
  words: 450,
  paragraphs: 6,
  lang: 'ja',
}, {
  onSwitchPair: (targetPairId) => {
    switchedPairs.push(targetPairId);
  },
});
await new Promise((r) => setTimeout(r, 40));
assert.match(livePolite.textContent, /Tokyo Essay.*450 words.*ready to weave/i);

assert.ok(preflightSwitchBtn, 'Expected [data-preflight-switch-pair] button');
preflightSwitchBtn.dispatchEvent({ type: 'click' });
assert.deepEqual(switchedPairs, ['ja-ko']);
assert.equal(pairSelect.dataset.switchSource, undefined);

livePolite.textContent = '';
renderPreflightResult('link', { title: 'Silent Essay', words: 300, paragraphs: 4, lang: 'en' }, { silent: true });
await new Promise((r) => setTimeout(r, 40));
assert.equal(livePolite.textContent, '', 'silent: true must suppress duplicate ready announcement');

// B. createFileImportController toggles aria-invalid + aria-describedby on #import-chapter without stealing focus
let extractPayload = {
  title: 'Book',
  kind: 'epub',
  chapters: [
    { title: 'Preface', words: 45, text: 'Too short', preview: 'Too short' },
    { title: 'Chapter 1', words: 320, text: 'Long enough '.repeat(160), preview: 'Long enough...' },
  ],
};
globalThis.fetch = async (url) => {
  if (String(url).includes('/api/import/extract')) {
    return { ok: true, status: 200, text: async () => JSON.stringify(extractPayload) };
  }
  throw new Error(`Unexpected fetch: ${url}`);
};

let submitResets = 0;
const fileCtrl = createFileImportController({
  applyImportMode() {},
  resetSubmitButton() { submitResets += 1; },
  findPairById: () => null,
});
fileInput.files = [{ name: 'book.epub', arrayBuffer: async () => new Uint8Array([1, 2, 3]).buffer }];
globalThis.document.activeElement = dropzone;
fileInput.dispatchEvent({ type: 'change' });
await new Promise((r) => setTimeout(r, 30));

assert.equal(fileCtrl.isChapterTooShort(), true);
assert.equal(chapterSelect.getAttribute('aria-invalid'), 'true');
assert.ok((chapterSelect.getAttribute('aria-describedby') || '').includes('import-chapter-preview'));
assert.equal(globalThis.document.activeElement, dropzone, 'short chapter error must not steal focus');
assert.ok(chapterPreview.innerHTML.includes('import-chapter-warn'));

// Switching to a valid chapter clears aria-invalid while preserving aria-describedby="import-chapter-preview"
chapterSelect.value = '1';
chapterSelect.dispatchEvent({ type: 'change' });
assert.equal(fileCtrl.isChapterTooShort(), false);
assert.equal(chapterSelect.getAttribute('aria-invalid'), null);
assert.equal(chapterSelect.getAttribute('aria-describedby'), 'import-chapter-preview');
assert.ok(submitResets > 0);

console.log('wave16b import modal a11y checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 16B import modal a11y checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave16b import modal a11y checks passed" in proc.stdout


def test_wave49a_audio_control_labels_and_tts_error_feedback() -> None:
    index = INDEX_HTML.read_text(encoding="utf-8")
    assert '<label for="player-voice" id="player-voice-label">Target voice</label>' in index
    assert '<select id="player-voice" class="player-voice-select"></select>' in index
    assert '<label for="player-base-voice" id="player-base-voice-label">Base voice</label>' in index
    assert '<select id="player-base-voice" class="player-voice-select"></select>' in index
    assert 'id="player-voice" class="player-voice-select" aria-label=' not in index
    assert 'id="player-base-voice" class="player-voice-select" aria-label=' not in index

    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

function makeEl(tag = 'div', id = '', attrs = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const classes = new Set();
  return {
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    textContent: '',
    innerHTML: '',
    className: '',
    value: '',
    dataset: {},
    isConnected: true,
    setAttribute(k, v) { attrMap.set(k, String(v)); },
    getAttribute(k) { return attrMap.has(k) ? attrMap.get(k) : null; },
    removeAttribute(k) { attrMap.delete(k); },
    classList: {
      add(...c) { c.forEach((x) => classes.add(x)); },
      remove(...c) { c.forEach((x) => classes.delete(x)); },
      toggle(cls, force) { force ? classes.add(cls) : classes.delete(cls); },
      contains(cls) { return classes.has(cls); },
    },
    addEventListener() {},
    removeEventListener() {},
    focus() {},
    contains(other) { return other === this; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
}

const elements = new Map();
const livePolite = makeEl('div', 'live-polite');
const liveAssertive = makeEl('div', 'live-assertive');
elements.set('#live-polite', livePolite);
elements.set('#live-assertive', liveAssertive);

globalThis.document = {
  activeElement: null,
  body: makeEl('body'),
  getElementById(id) { return elements.get(`#${id}`) || null; },
  querySelector(sel) { return elements.get(sel) || null; },
  querySelectorAll() { return []; },
};
globalThis.window = {
  speechSynthesis: {
    getVoices: () => [
      { name: 'Korean Voice', lang: 'ko-KR', voiceURI: 'ko-1', localService: true },
      { name: 'English Voice', lang: 'en-US', voiceURI: 'en-1', localService: true },
    ],
    addEventListener() {},
    removeEventListener() {},
  },
};

const { buildCardStageHtml } = await importLocal('packages/ui/static/js/views/study-tabs.js');
const { DEFAULT_PAIR } = await importLocal('packages/ui/static/js/lib/default-pair.js');
const { hydrateLanguage } = await importLocal('packages/ui/static/js/lib/language.js');
const speechEngine = await importLocal('packages/ui/static/js/lib/speech-engine.js');
const { syncPlayerVoiceOptions } = await importLocal('packages/ui/static/js/components/read-player.js');
const { playPreviewBlob, stopPreviewAudio } = await importLocal('packages/ui/static/js/modals/settings-tts/preview.js');

// 1. Produce prompt button uses visible text 'Hear sentence' without mismatched aria-label
const sampleCard = { term: 'hola', gloss: 'hello', context: 'Hola amigo.', pos: 'noun' };
const produceHtml = buildCardStageHtml(sampleCard, {
  isProduce: true,
  blank: { kind: 'word', sentence: '_____ amigo.' },
  langLabel: 'Spanish',
  index: 0,
  total: 1,
});
assert.ok(produceHtml.includes('id="card-context-hear"'));
assert.ok(produceHtml.includes('>Hear sentence</button>'));
assert.ok(!produceHtml.includes('aria-label="Hear context sentence"'), 'Produce button must not set mismatched aria-label');

// Recognise prompt keeps aria-label="Hear context sentence" which starts with visible 'Hear'
const recogniseHtml = buildCardStageHtml(sampleCard, {
  isProduce: false,
  blank: null,
  langLabel: 'Spanish',
  index: 0,
  total: 1,
});
assert.ok(recogniseHtml.includes('aria-label="Hear context sentence"'));
assert.ok(recogniseHtml.includes('>Hear</button>'));

const audioInstances = [];
globalThis.Audio = class FakeAudio {
  constructor(src) {
    this.src = src;
    this.onended = null;
    this.onerror = null;
    audioInstances.push(this);
  }
  play() { return Promise.resolve(); }
  pause() {}
};
URL.createObjectURL = () => 'blob:wave49a-preview';
URL.revokeObjectURL = () => {};

// 2. populateRoleSelect removes aria-label when <label for> exists and sets full fallback aria-label when missing
const EN_KO_PAIR = {
  ...DEFAULT_PAIR,
  id: 'en-ko',
  base: { ...DEFAULT_PAIR.base, code: 'en', name: 'English', tts_locales: ['en-US'] },
  target: { ...DEFAULT_PAIR.target, code: 'ko', name: 'Korean', tts_locales: ['ko-KR'] },
};
hydrateLanguage(EN_KO_PAIR);
speechEngine.setSpeechPair(EN_KO_PAIR);
speechEngine.updateTtsConfig({
  provider: 'kokoro',
  ready: true,
  voices: [{ id: 'af_heart', name: 'Heart', lang: 'en' }],
});

const targetSel = makeEl('select', 'player-voice', { 'aria-label': 'Stale label' });
const baseSel = makeEl('select', 'player-base-voice', { 'aria-label': 'Stale base label' });
const targetLabel = makeEl('label', 'player-voice-label');
const baseLabel = makeEl('label', 'player-base-voice-label');
const noteEl = makeEl('p', 'player-voices-note');
elements.set('#player-voice', targetSel);
elements.set('#player-base-voice', baseSel);
elements.set('#player-voice-label', targetLabel);
elements.set('#player-base-voice-label', baseLabel);
elements.set('#player-voices-note', noteEl);

syncPlayerVoiceOptions();
assert.equal(targetLabel.textContent, 'Korean voice (Browser fallback)');
assert.equal(targetSel.getAttribute('aria-label'), null, 'aria-label must be removed when #player-voice-label exists');
assert.equal(baseLabel.textContent, 'English voice');
assert.equal(baseSel.getAttribute('aria-label'), null, 'aria-label must be removed when #player-base-voice-label exists');

// Isolated DOM fragment without labelEl sets full fallback label in aria-label
elements.delete('#player-voice-label');
syncPlayerVoiceOptions();
assert.equal(targetSel.getAttribute('aria-label'), 'Korean voice (Browser fallback)');

// 3. playPreviewBlob routes audio.onerror through setTtsTestResult and ignores stale errors

const resultEl = makeEl('div', 'settings-tts-test-result');
await playPreviewBlob({
  resultEl,
  loadBlob: async () => new Blob(['audio']),
  errorAnnouncement: 'Voice sample playback failed.',
});
assert.equal(resultEl.textContent, '✓ Sample synthesized');
const firstAudio = audioInstances[0];
firstAudio.onerror();
assert.equal(resultEl.textContent, '✗ Voice sample playback failed.');
assert.equal(resultEl.className, 'settings-test-result err');
await new Promise((r) => setTimeout(r, 80));
assert.equal(liveAssertive.textContent, 'Voice sample playback failed.');

// Stale audio.onerror after stopPreviewAudio must not overwrite newer banner
await playPreviewBlob({
  resultEl,
  loadBlob: async () => new Blob(['audio2']),
  errorAnnouncement: 'Stale error.',
});
const secondAudio = audioInstances[1];
const savedHandler = secondAudio.onerror;
stopPreviewAudio();
resultEl.textContent = '✓ Newer banner';
resultEl.className = 'settings-test-result ok';
savedHandler();
assert.equal(resultEl.textContent, '✓ Newer banner');

// When resultEl is null, audio.onerror falls back to assertive announce
liveAssertive.textContent = '';
await playPreviewBlob({
  resultEl: null,
  loadBlob: async () => new Blob(['audio3']),
  errorAnnouncement: 'Null resultEl playback failed.',
});
audioInstances[2].onerror();
await new Promise((r) => setTimeout(r, 80));
assert.equal(liveAssertive.textContent, 'Null resultEl playback failed.');

console.log('wave49a audio a11y checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 49A audio a11y checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave49a audio a11y checks passed" in proc.stdout




