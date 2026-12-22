"""Wave 7C-1 tests: activity drawer modal dialog, keyed reconciliation, and stream degraded banner."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
INDEX_HTML = ROOT / "packages" / "ui" / "static" / "index.html"


def _find_browser_executable() -> str | None:
    candidates = [
        os.environ.get("CHROME_PATH"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("msedge"),
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/status", timeout=2) as res:
                if res.status == 200:
                    return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError(f"Server at {base_url} did not become ready within {timeout}s")


def test_activity_drawer_static_modal_and_banner_markup() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '<div id="activity-layer">' in html
    assert '<aside id="activity" class="activity" hidden role="dialog" aria-modal="true" aria-labelledby="activity-title" tabindex="-1">' in html
    assert '<h2 id="activity-title">Activity</h2>' in html
    assert '<div id="activity-status" class="activity-status" role="status" aria-live="polite" hidden></div>' in html
    assert '<div class="activity-list" id="activity-list"></div>' in html
    list_line = next(line for line in html.splitlines() if 'id="activity-list"' in line)
    assert 'role="status"' not in list_line
    assert 'aria-live=' not in list_line


def test_jobs_degraded_banner_and_diagnostics_in_node() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")

    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const elements = new Map();
function makeEl(id, { tag = 'DIV', hidden = false } = {}) {
  const attrs = new Map();
  const listeners = new Map();
  const el = {
    id,
    tagName: tag,
    nodeType: 1,
    hidden,
    disabled: false,
    inert: false,
    isConnected: true,
    dataset: {},
    children: [],
    style: {},
    textContent: '',
    innerHTML: '',
    classList: {
      _set: new Set(),
      add(...xs) { xs.forEach((x) => this._set.add(x)); },
      remove(...xs) { xs.forEach((x) => this._set.delete(x)); },
      toggle(x, v) { if (v) this._set.add(x); else this._set.delete(x); },
      contains(x) { return this._set.has(x); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    querySelector(sel) {
      if (sel.startsWith('#')) return elements.get(sel.slice(1)) || null;
      return null;
    },
    querySelectorAll() { return []; },
    contains(other) { return other === this || this.children.includes(other); },
    closest() { return null; },
    focus() { globalThis.document.activeElement = this; },
    replaceChildren() { this.children = []; },
    append(...nodes) { this.children.push(...nodes); },
    remove() {},
  };
  if (id) elements.set(id, el);
  return el;
}

const body = makeEl('body', { tag: 'BODY' });
const mainEl = makeEl('view', { tag: 'MAIN' });
const activityLayer = makeEl('activity-layer');
const activityScrim = makeEl('activity-scrim', { hidden: true });
const activityPanel = makeEl('activity', { tag: 'ASIDE', hidden: true });
const activityStatus = makeEl('activity-status', { hidden: true });
const activityList = makeEl('activity-list');
const activityClear = makeEl('activity-clear', { tag: 'BUTTON' });
const activityClose = makeEl('activity-close', { tag: 'BUTTON' });
const btnActivity = makeEl('btn-activity', { tag: 'BUTTON', hidden: true });
const jobPill = makeEl('job-pill', { tag: 'SPAN', hidden: true });
const toasts = makeEl('toasts');
const livePolite = makeEl('live-polite');
livePolite.setAttribute('data-live-announcer', 'polite');
const liveAssertive = makeEl('live-assertive');
liveAssertive.setAttribute('data-live-announcer', 'assertive');
body.children = [mainEl, activityLayer, toasts, livePolite, liveAssertive];
activityLayer.children = [activityScrim, activityPanel];

globalThis.document = {
  body,
  activeElement: body,
  getElementById: (id) => elements.get(id) || null,
  querySelector: (sel) => (sel.startsWith('#') ? elements.get(sel.slice(1)) || null : null),
  querySelectorAll: () => [],
  addEventListener() {},
};

const sources = [];
class FakeEventSource {
  constructor(url) {
    this.url = url;
    this.closed = false;
    sources.push(this);
  }
  close() { this.closed = true; }
}

globalThis.window = {
  EventSource: FakeEventSource,
  addEventListener() {},
};
globalThis.EventSource = FakeEventSource;

let failPoll = true;
globalThis.fetch = async (url) => {
  if (String(url).endsWith('/api/jobs')) {
    if (failPoll) {
      throw new Error('server unreachable');
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ jobs: [] }),
    };
  }
  throw new Error(`Unexpected URL: ${url}`);
};

const origWarn = console.warn;
const origError = console.error;
console.warn = () => {};
console.error = () => {};

try {
  const { clearRecentErrors, getRecentErrors } = await importLocal('packages/ui/static/js/lib/diag.js');
  const { connectJobStream, loadJobs, onJobUpdate, stopPolling, updateJob } = await importLocal('packages/ui/static/js/components/jobs.js');

  clearRecentErrors();
  connectJobStream();
  assert.equal(sources.length, 1);
  assert.equal(sources[0].closed, false);

  // Calling connectJobStream twice closes the first EventSource before creating the second
  connectJobStream();
  assert.equal(sources.length, 2);
  assert.equal(sources[0].closed, true, 'second connectJobStream must close prior EventSource');
  assert.equal(sources[1].closed, false);

  // Malformed JSON logs warning and does not throw
  sources[1].onmessage({ data: '{invalid json' });
  assert.ok(getRecentErrors().some((e) => e.scope === 'jobs' && /Malformed job stream payload/.test(e.message)));

  // SSE disconnect shows degraded banner and logs warning; failed fallback poll keeps banner visible
  sources[1].onerror(new Error('stream dropped'));
  assert.equal(sources[1].closed, true);
  assert.equal(activityStatus.hidden, false, 'degraded banner must appear on SSE disconnect');
  assert.ok(activityStatus.textContent.length > 0);

  await new Promise((r) => setTimeout(r, 20));
  assert.equal(activityStatus.hidden, false, 'degraded banner must stay visible when fallback poll fails');
  assert.ok(getRecentErrors().some((e) => e.scope === 'jobs' && /Fallback job poll failed/.test(e.message)));

  // Recovery via successful loadJobs clears degraded banner
  failPoll = false;
  await loadJobs();
  assert.equal(activityStatus.hidden, true, 'degraded banner must clear after successful poll/load');
  assert.equal(activityStatus.textContent, '');

  // Listener error is logged via diag.js instead of swallowed silently
  clearRecentErrors();
  const unsub = onJobUpdate(() => { throw new Error('listener kaboom'); });
  updateJob({ id: 'j-err', title: 'Test', status: 'running', fraction: 0.2, created_at: 1 });
  unsub();
  assert.ok(getRecentErrors().some((e) => e.scope === 'jobs' && e.level === 'error' && e.error?.message === 'listener kaboom'));

  stopPolling();
} finally {
  console.warn = origWarn;
  console.error = origError;
}

console.log('wave7c jobs degraded banner checks passed');
"""
    started = time.monotonic()
    res = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    elapsed = time.monotonic() - started
    assert res.returncode == 0, f"Node test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "wave7c jobs degraded banner checks passed" in res.stdout
    assert elapsed < 2.0, f"Expected Node subprocess to exit promptly after stopPolling(), took {elapsed:.2f}s"


def test_activity_modal_trap_scrim_and_keyed_reconciliation_browser(tmp_path: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("playwright not installed")

    browser_bin = _find_browser_executable()
    if not browser_bin:
        pytest.skip("No Chrome/Chromium/Edge binary found")

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env.update(
        {
            "DIGLOT_DATA": str(data_dir),
            "DIGLOT_CORPUS": str(ROOT / "corpus"),
            "DIGLOT_PAIR": "en-es",
            "LLM_BASE_URL": "",
            "LLM_API_KEY": "",
            "LLM_MODEL": "",
        }
    )

    proc = subprocess.Popen(
        [sys.executable, "run.py", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        _wait_ready(base_url)
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=browser_bin,
                headless=True,
                args=["--no-sandbox", "--disable-gpu"],
            )
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.goto(f"{base_url}/#/library", wait_until="domcontentloaded")
            page.wait_for_selector(".card", timeout=15000)

            # Seed two jobs via the live jobs module (one running, one done with diagnostics <details>)
            page.evaluate(
                """async () => {
                const jobsMod = await import('/static/js/components/jobs.js');
                window.__jobsMod = jobsMod;
                jobsMod.updateJob({
                  id: 'job-run',
                  kind: 'import',
                  title: 'Running Essay',
                  status: 'running',
                  step: 'Weaving paragraph 1 of 4',
                  fraction: 0.25,
                  elapsed: 12,
                  created_at: 200,
                });
                jobsMod.updateJob({
                  id: 'job-done',
                  kind: 'import',
                  title: 'Finished Essay',
                  status: 'done',
                  elapsed: 48,
                  created_at: 100,
                  result: {
                    slug: 'finished-essay',
                    words: 420,
                    target_ratio: 0.38,
                    level: 'B1',
                    usage: { total_tokens: 1800, prompt_tokens: 1200, cached_tokens: 600 },
                  },
                });
                const btn = document.getElementById('btn-activity');
                btn.hidden = false;
                btn.focus();
              }"""
            )

            # 1. Open #activity: modal semantics, inert background, focus inside drawer
            page.locator("#btn-activity").click()
            page.wait_for_selector("#activity", state="visible", timeout=5000)

            modal_state = page.evaluate(
                """() => {
                const panel = document.getElementById('activity');
                const list = document.getElementById('activity-list');
                const layer = document.getElementById('activity-layer');
                const main = document.getElementById('view');
                const topbar = document.querySelector('.topbar');
                const livePolite = document.getElementById('live-polite');
                return {
                  role: panel.getAttribute('role'),
                  ariaModal: panel.getAttribute('aria-modal'),
                  labelledBy: panel.getAttribute('aria-labelledby'),
                  titleId: document.getElementById('activity-title')?.textContent?.trim(),
                  listRole: list.getAttribute('role'),
                  listLive: list.getAttribute('aria-live'),
                  mainInert: Boolean(main.inert),
                  topbarInert: Boolean(topbar.inert),
                  layerInert: Boolean(layer.inert),
                  livePoliteInert: Boolean(livePolite.inert),
                  focusInside: panel.contains(document.activeElement),
                };
              }"""
            )
            assert modal_state["role"] == "dialog"
            assert modal_state["ariaModal"] == "true"
            assert modal_state["labelledBy"] == "activity-title"
            assert modal_state["titleId"] == "Activity"
            assert modal_state["listRole"] is None
            assert modal_state["listLive"] is None
            assert modal_state["mainInert"] is True
            assert modal_state["topbarInert"] is True
            assert modal_state["layerInert"] is False
            assert modal_state["livePoliteInert"] is False
            assert modal_state["focusInside"] is True

            # 2. Tab and Shift+Tab trap inside #activity
            page.evaluate("() => document.getElementById('activity-clear').focus()")
            page.keyboard.press("Shift+Tab")
            after_shift_tab = page.evaluate("() => document.getElementById('activity').contains(document.activeElement)")
            assert after_shift_tab is True
            page.keyboard.press("Tab")
            after_tab = page.evaluate("() => document.activeElement?.id")
            assert after_tab == "activity-clear"

            # 3. Keyed reconciliation preserves focus on Cancel button AND open <details> on another card across progress ticks
            page.evaluate(
                """() => {
                const details = document.querySelector('[data-job-id="job-done"] .job-details');
                details.open = true;
                window.__doneCardNode = document.querySelector('[data-job-id="job-done"]');
                document.querySelector('[data-job-cancel="job-run"]').focus();
              }"""
            )
            page.evaluate(
                """() => {
                window.__jobsMod.updateJob({
                  id: 'job-run',
                  kind: 'import',
                  title: 'Running Essay',
                  status: 'running',
                  step: 'Weaving paragraph 3 of 4',
                  fraction: 0.75,
                  elapsed: 24,
                  created_at: 200,
                });
              }"""
            )
            after_tick = page.evaluate(
                """() => ({
                activeCancel: document.activeElement?.dataset?.jobCancel || '',
                detailsOpen: Boolean(document.querySelector('[data-job-id="job-done"] .job-details')?.open),
                doneCardPreserved: document.querySelector('[data-job-id="job-done"]') === window.__doneCardNode,
                stepText: document.querySelector('[data-job-id="job-run"] .job-step')?.textContent || '',
              })"""
            )
            assert after_tick["activeCancel"] == "job-run"
            assert after_tick["detailsOpen"] is True
            assert after_tick["doneCardPreserved"] is True
            assert "paragraph 3 of 4" in after_tick["stepText"]

            # 4. Degraded-state banner displays cleanly inside #activity without stealing focus
            page.evaluate("() => window.__jobsMod.setJobStreamDegraded('Live job updates disconnected — retrying in the background.')")
            banner_state = page.evaluate(
                """() => {
                const banner = document.getElementById('activity-status');
                return {
                  hidden: banner.hidden,
                  role: banner.getAttribute('role'),
                  ariaLive: banner.getAttribute('aria-live'),
                  text: banner.textContent,
                  stillOnCancel: document.activeElement?.dataset?.jobCancel || '',
                };
              }"""
            )
            assert banner_state["hidden"] is False
            assert banner_state["role"] == "status"
            assert banner_state["ariaLive"] == "polite"
            assert "disconnected" in banner_state["text"].lower()
            assert banner_state["stillOnCancel"] == "job-run"

            # Capture a verification screenshot of the open modal drawer with degraded banner & open details
            screenshot_path = tmp_path / "wave7c_activity_modal.png"
            page.screenshot(path=str(screenshot_path))
            assert screenshot_path.is_file() and screenshot_path.stat().st_size > 0

            page.evaluate("() => window.__jobsMod.clearJobStreamDegraded()")
            assert page.evaluate("() => document.getElementById('activity-status').hidden") is True

            # 5. State transition removes Cancel button -> focus moves cleanly to replacement action (not body)
            page.evaluate(
                """() => {
                window.__jobsMod.updateJob({
                  id: 'job-run',
                  kind: 'import',
                  title: 'Running Essay',
                  status: 'done',
                  elapsed: 35,
                  created_at: 200,
                  result: { slug: 'running-essay', words: 310, target_ratio: 0.41, level: 'B1' },
                });
              }"""
            )
            after_done = page.evaluate(
                """() => ({
                tag: document.activeElement?.tagName,
                inCard: Boolean(document.querySelector('[data-job-id="job-run"]')?.contains(document.activeElement)),
                jobOpen: document.activeElement?.dataset?.jobOpen || '',
                jobDismiss: document.activeElement?.dataset?.jobDismiss || '',
              })"""
            )
            assert after_done["inCard"] is True
            assert after_done["jobOpen"] == "running-essay" or after_done["jobDismiss"] == "job-run"

            # 6. Scrim click dismisses #activity, clears background inertness, and restores focus to #btn-activity
            page.locator("#activity-scrim").click(position={"x": 40, "y": 120})
            page.wait_for_selector("#activity", state="hidden", timeout=5000)
            after_scrim = page.evaluate(
                """() => ({
                mainInert: Boolean(document.getElementById('view').inert),
                topbarInert: Boolean(document.querySelector('.topbar').inert),
                activeId: document.activeElement?.id || '',
              })"""
            )
            assert after_scrim["mainInert"] is False
            assert after_scrim["topbarInert"] is False
            assert after_scrim["activeId"] == "btn-activity"

            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
