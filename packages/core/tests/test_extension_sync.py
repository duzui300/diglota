"""Automated drift, manifest, syntax, and Node unit tests for the MV3 extension."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXT_DIR = ROOT / "packages" / "extension"
UI_JS_DIR = ROOT / "packages" / "ui" / "static" / "js"
SYNC_SCRIPT = ROOT / "tools" / "sync_extension_assets.py"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    return node


def test_extension_assets_in_sync() -> None:
    proc = subprocess.run(
        [sys.executable, str(SYNC_SCRIPT), "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"sync --check failed:\n{proc.stdout}\n{proc.stderr}"


def test_extension_manifest_mv3_contract() -> None:
    manifest_path = EXT_DIR / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert manifest["name"] == "Diglota Clipper"
    assert manifest["version"]
    assert manifest["background"]["service_worker"] == "service-worker.js"
    assert manifest["background"]["type"] == "module"
    assert manifest["action"]["default_popup"] == "popup.html"
    assert manifest["options_ui"]["page"] == "options.html"

    perms = set(manifest["permissions"])
    assert {"activeTab", "scripting", "storage", "alarms", "notifications", "contextMenus"} <= perms

    host_perms = manifest["host_permissions"]
    assert "<all_urls>" not in host_perms
    assert all(
        entry.startswith(("http://127.0.0.1/", "http://localhost/"))
        for entry in host_perms
    ), f"non-loopback host permission: {host_perms}"

    for size in ("16", "32", "48", "128"):
        icon_rel = manifest["icons"][size]
        icon_file = EXT_DIR / icon_rel
        assert icon_file.is_file(), f"missing icon {icon_rel}"
        assert icon_file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert manifest["action"]["default_icon"][size] == icon_rel

    gecko = manifest.get("browser_specific_settings", {}).get("gecko", {})
    assert gecko.get("id")
    assert gecko.get("strict_min_version")


def test_all_frontend_and_extension_js_pass_node_syntax_check() -> None:
    if os.environ.get("CI"):
        pytest.skip("JavaScript syntax check is covered by the CI quality job")
    node = _require_node()
    js_files = sorted(
        list(UI_JS_DIR.rglob("*.js")) + list(EXT_DIR.rglob("*.js"))
    )
    assert js_files
    for js_file in js_files:
        proc = subprocess.run(
            [node, "--check", str(js_file)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, f"syntax error in {js_file.relative_to(ROOT)}:\n{proc.stderr}"


def test_shared_modules_and_extension_helpers_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const { createApiClient } = await importLocal('packages/ui/static/js/lib/api.js');
const { renderWeaveControlsHtml, weaveExampleHtml } = await importLocal('packages/ui/static/js/lib/weave-controls.js');
const { renderJobCardHtml, formatTokens, cleanJobTitle, elapsedText } = await importLocal('packages/ui/static/js/lib/job-card.js');
const { normalizeServerUrl, probeServer, discoverServer } = await importLocal('packages/extension/lib/server.js');

{
  const calls = [];
  const fakeFetch = async (url, init) => {
    calls.push({ url, init });
    if (url.endsWith('/api/import/inspect')) {
      return {
        ok: false,
        status: 422,
        text: async () => JSON.stringify({
          detail: 'Page blocked automated fetch',
          code: 'blocked_bot',
          suggest_extension: true,
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ ok: true }),
    };
  };

  const client = createApiClient({ baseUrl: 'http://127.0.0.1:8787///', fetchImpl: fakeFetch });
  const okData = await client('api/status');
  assert.deepEqual(okData, { ok: true });
  assert.equal(calls[0].url, 'http://127.0.0.1:8787/api/status');
  assert.equal(calls[0].init.headers['X-Diglota-Request'], '1');
  assert.equal(calls[0].init.headers['Content-Type'], 'application/json');

  await assert.rejects(
    () => client('/api/import/inspect', { method: 'POST', body: { url: 'https://example.com' } }),
    (err) => {
      assert.equal(err.status, 422);
      assert.equal(err.data.code, 'blocked_bot');
      assert.equal(err.data.suggest_extension, true);
      assert.match(err.message, /blocked automated fetch/);
      return true;
    },
  );
}

{
  const opts = {
    default_level: 'B1',
    min_ratio: 0.15,
    max_ratio: 0.75,
    levels: [
      { code: 'auto', name: 'Match deck', grammar: 'Adaptive', suggested_ratio: 0.35 },
      { code: 'B1', name: 'Intermediate', grammar: 'Core <grammar>', suggested_ratio: 0.40 },
    ],
    amounts: [
      { label: 'Light', ratio: 0.25, note: 'Gentle' },
      { label: 'Balanced', ratio: 0.40, note: 'Default' },
    ],
    weaves: [
      { code: 'chunk', name: 'Mixed', blurb: 'Phrases <safe>', example: '**hola** (*hello*)' },
      { code: 'sentence', name: 'Whole', blurb: 'Full sentences', example: '**buenos días**' },
    ],
  };
  const html = renderWeaveControlsHtml(
    opts,
    { level: 'B1', ratio: 0.40, weave: 'chunk' },
    { targetLabel: 'Spanish <script>' },
  );
  assert.ok(html.includes('Spanish &lt;script&gt;'));
  assert.ok(html.includes('id="level-chips"'));
  assert.ok(html.includes('id="import-ratio"'));
  assert.ok(html.includes('id="weave-chips"'));
  assert.ok(html.includes('<bdi><strong>hola</strong></bdi> (<em>hello</em>)'));
  assert.equal(weaveExampleHtml('<img src=x> **ok**'), '&lt;img src=x&gt; <bdi><strong>ok</strong></bdi>');

  assert.equal(formatTokens(1540), '1.5k');
  assert.equal(formatTokens(420), '420');
  assert.equal(cleanJobTitle('News · Daily — Special'), 'News, Daily. Special');
  assert.equal(elapsedText(125), '2 min');

  const card = renderJobCardHtml(
    {
      id: 'job-1',
      title: 'Test <Title>',
      status: 'done',
      elapsed: 45,
      result: {
        slug: 'my-lesson',
        words: 320,
        target_ratio: 0.42,
        level: 'B1',
        usage: { total_tokens: 2400, prompt_tokens: 1800, cached_tokens: 900 },
        spread: 0.55,
        retained: 0.85,
      },
    },
    { targetLabel: 'Spanish', openLabel: 'Read it', showDismiss: true },
  );
  assert.ok(card.includes('Test &lt;Title&gt;'));
  assert.ok(card.includes('2.4k tokens (50% cached)'));
  assert.ok(card.includes('data-job-open="my-lesson"'));
  assert.ok(card.includes('data-job-dismiss="job-1"'));
  assert.ok(card.includes('85% of source text retained'));
}

{
  assert.equal(normalizeServerUrl('http://127.0.0.1:8787/'), 'http://127.0.0.1:8787');
  assert.equal(normalizeServerUrl('http://localhost:18787///'), 'http://localhost:18787');
  assert.equal(normalizeServerUrl('https://127.0.0.1:8787'), null);
  assert.equal(normalizeServerUrl('https://localhost:8787'), null);
  assert.equal(normalizeServerUrl('http://[::1]:8787'), null);
  assert.equal(normalizeServerUrl('http://example.com:8787'), null);
  assert.equal(normalizeServerUrl('javascript:alert(1)'), null);
  assert.equal(normalizeServerUrl('http://user:pass@127.0.0.1:8787'), null);
  assert.equal(normalizeServerUrl('http://127.0.0.1:8787/?q=1'), null);

  const probeNotDiglota = await probeServer('http://127.0.0.1:8787', {
    fetchImpl: async () => ({ ok: true, status: 200, json: async () => ({ app: 'other' }) }),
  });
  assert.equal(probeNotDiglota.ok, false);

  const found = await discoverServer({
    savedUrl: '',
    fetchImpl: async (url) => {
      if (url.startsWith('http://127.0.0.1:18787/')) {
        return { ok: true, status: 200, json: async () => ({ app: 'diglota', mode: 'desktop' }) };
      }
      throw new Error('ECONNREFUSED');
    },
  });
  assert.equal(found.ok, true);
  assert.equal(found.baseUrl, 'http://127.0.0.1:18787');
  assert.equal(found.status.mode, 'desktop');
}

{
  const captureSource = fs.readFileSync(path.join(root, 'packages/extension/capture.js'), 'utf8');
  const sandbox = { TextEncoder, URL };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(captureSource, sandbox);
  assert.equal(typeof sandbox.__diglotaCapture, 'function');

  function makeText(value) {
    return { nodeType: 3, nodeValue: String(value), get textContent() { return this.nodeValue; } };
  }

  function escapeAttr(s) {
    return String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  }

  function escapeText(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  function makeEl(tag, attrs = {}, children = [], extras = {}) {
    const attrMap = new Map(Object.entries(attrs));
    const el = {
      nodeType: 1,
      tagName: tag.toUpperCase(),
      childNodes: [],
      hidden: Boolean(extras.hidden),
      shadowRoot: extras.shadowRoot || null,
      assignedNodes: extras.assignedNodes || undefined,
      _style: extras.style || {},
      get attributes() {
        return [...attrMap.entries()].map(([name, value]) => ({ name, value }));
      },
      getAttribute(name) {
        const key = [...attrMap.keys()].find((k) => k.toLowerCase() === name.toLowerCase());
        return key !== undefined ? attrMap.get(key) : null;
      },
      setAttribute(name, value) {
        attrMap.set(name, String(value));
      },
      appendChild(child) {
        this.childNodes.push(child);
        return child;
      },
      get textContent() {
        return this.childNodes.map((c) => c.textContent || c.nodeValue || '').join('');
      },
      set textContent(v) {
        this.childNodes = v ? [makeText(v)] : [];
      },
      get innerText() { return this.textContent; },
      get outerHTML() {
        const lower = tag.toLowerCase();
        const attrStr = [...attrMap.entries()].map(([k, v]) => ` ${k}="${escapeAttr(v)}"`).join('');
        if (lower === 'input' || lower === 'meta' || lower === 'link' || lower === 'img') {
          return `<${lower}${attrStr}>`;
        }
        const inner = this.childNodes.map((c) => (c.nodeType === 3 ? escapeText(c.nodeValue) : c.outerHTML)).join('');
        return `<${lower}${attrStr}>${inner}</${lower}>`;
      },
    };
    for (const child of children) {
      el.appendChild(typeof child === 'string' ? makeText(child) : child);
    }
    return el;
  }

  const head = makeEl('head', {}, [
    makeEl('title', {}, ['Sample Essay']),
    makeEl('meta', { property: 'og:title', content: 'Clean OG Title' }),
    makeEl('meta', { name: 'csrf-token', content: 'LEAKED_CSRF_META' }),
    makeEl('meta', { name: 'authenticity_token', content: 'LEAKED_AUTH_META' }),
    makeEl('meta', { property: 'session-secret', content: 'LEAKED_SESSION_META' }),
    makeEl('meta', { 'http-equiv': 'x-csrf-token', content: 'LEAKED_HTTPEQUIV_META' }),
    makeEl('link', { rel: 'canonical', href: 'https://example.com/essay' }),
    makeEl('link', { rel: 'stylesheet', href: 'https://example.com/app.css' }),
    makeEl('style', {}, ['body { color: red; }']),
    makeEl('script', { type: 'application/ld+json' }, ['{"@type":"Article","headline":"Sample Essay"}']),
    makeEl('script', {}, ['window.__secret = "leak";']),
  ]);

  const slottedProse = makeEl('p', {}, ['Projected light-DOM paragraph via slot.']);
  const slotEl = makeEl('slot', {}, [], {
    assignedNodes: () => [slottedProse],
  });

  const shadowArticle = makeEl('article', {}, [slottedProse], {
    shadowRoot: {
      childNodes: [
        makeEl('p', {}, ['Shadow paragraph inside article.']),
        makeEl('div', { class: 'slot-wrap' }, [slotEl]),
      ],
    },
  });

  const body = makeEl('body', {}, [
    makeEl('div', { id: 'hidden-css' }, ['Secret hidden nav'], { style: { display: 'none' } }),
    makeEl('div', { id: 'hidden-aria', 'aria-hidden': 'true' }, ['Hidden aria']),
    makeEl('input', { type: 'hidden', name: 'csrf', value: 'TOP_SECRET_TOKEN' }),
    makeEl('textarea', { name: 'draft' }, ['PRIVATE_USER_DRAFT']),
    makeEl('img', { src: 'data:image/png;base64,AAAA', alt: 'inline' }),
    makeEl('img', { src: 'https://example.com/pic.jpg', alt: 'real' }),
    makeEl('script', {}, ['alert(1)']),
    makeEl('svg', {}, ['<path/>']),
    shadowArticle,
    makeEl('p', {}, ['Main article body paragraph with plenty of readable text.']),
  ]);

  const rootEl = makeEl('html', {}, [head, body]);
  const fakeDoc = {
    title: 'Sample Essay',
    contentType: 'text/html',
    documentElement: rootEl,
    head,
    body,
    createElement: (tag) => makeEl(tag),
    createTextNode: (v) => makeText(v),
    querySelector: () => shadowArticle,
    querySelectorAll: () => [shadowArticle],
  };
  const fakeWin = {
    location: { href: 'https://example.com/essay', protocol: 'https:' },
    getComputedStyle: (el) => el._style || {},
    getSelection: () => ({ toString: () => 'Selected passage longer than twenty five characters.' }),
  };

  const result = sandbox.__diglotaCapture(fakeDoc, fakeWin);
  assert.equal(result.ok, true);
  assert.equal(result.title, 'Sample Essay');
  assert.equal(result.selectionText, 'Selected passage longer than twenty five characters.');
  assert.ok(result.html.includes('<title>Sample Essay</title>'));
  assert.ok(result.html.includes('og:title'));
  assert.ok(!result.html.includes('LEAKED_CSRF_META'));
  assert.ok(!result.html.includes('LEAKED_AUTH_META'));
  assert.ok(!result.html.includes('LEAKED_SESSION_META'));
  assert.ok(!result.html.includes('LEAKED_HTTPEQUIV_META'));
  assert.ok(result.html.includes('application/ld+json'));
  assert.ok(result.html.includes('rel="canonical"'));
  assert.ok(result.html.includes('data-diglota-hidden="1"'));
  assert.ok(result.html.includes('Shadow paragraph inside article.'));
  assert.ok(result.html.includes('Projected light-DOM paragraph via slot.'));
  assert.ok(result.html.includes('https://example.com/pic.jpg'));
  assert.ok(!result.html.includes('__secret'));
  assert.ok(!result.html.includes('alert(1)'));
  assert.ok(!result.html.includes('<style'));
  assert.ok(!result.html.includes('<svg'));
  assert.ok(!result.html.includes('TOP_SECRET_TOKEN'));
  assert.ok(!result.html.includes('PRIVATE_USER_DRAFT'));
  assert.ok(!result.html.includes('data:image/png'));

  const longQueryUrl = `https://example.com/articles/long-story?utm=${'x'.repeat(2500)}#section`;
  const cappedResult = sandbox.__diglotaCapture(
    { ...fakeDoc, title: 'T'.repeat(550) },
    {
      ...fakeWin,
      location: { href: longQueryUrl, protocol: 'https:' },
      getSelection: () => ({ toString: () => 'S'.repeat(510000) }),
    },
  );
  assert.equal(cappedResult.title.length, 400);
  assert.equal(cappedResult.url, 'https://example.com/articles/long-story');
  assert.equal(cappedResult.selectionText.length, 480000);

  const hugePathUrl = `https://example.com/${'p'.repeat(2100)}`;
  const hugePathResult = sandbox.__diglotaCapture(fakeDoc, {
    ...fakeWin,
    location: { href: hugePathUrl, protocol: 'https:' },
  });
  assert.equal(hugePathResult.url, '');

  const shortTeaser = makeEl('article', {}, [makeEl('p', {}, ['Tiny teaser'])]);
  const mainEssay = makeEl('article', {}, [makeEl('p', {}, ['Real full essay body text '.repeat(100)])]);
  const filler = makeEl('div', {}, ['X'.repeat(4 * 1024 * 1024)]);
  const bigBody = makeEl('body', {}, [shortTeaser, mainEssay, filler]);
  const bigRoot = makeEl('html', {}, [head, bigBody]);
  const bigDoc = {
    title: 'Big Page',
    contentType: 'text/html',
    documentElement: bigRoot,
    head,
    body: bigBody,
    createElement: (tag) => makeEl(tag),
    createTextNode: (v) => makeText(v),
    querySelectorAll: () => [shortTeaser, mainEssay],
  };
  const bigResult = sandbox.__diglotaCapture(bigDoc, fakeWin);
  assert.equal(bigResult.truncated, true);
  assert.ok(bigResult.html.includes('Real full essay body text'));
  assert.ok(!bigResult.html.includes('Tiny teaser'));

  const blockedChrome = sandbox.__diglotaCapture(fakeDoc, {
    location: { href: 'chrome://extensions', protocol: 'chrome:' },
  });
  assert.equal(blockedChrome.ok, false);
  assert.equal(blockedChrome.code, 'unsupported_page');

  const blockedPdf = sandbox.__diglotaCapture(
    { ...fakeDoc, contentType: 'application/pdf' },
    fakeWin,
  );
  assert.equal(blockedPdf.ok, false);
  assert.equal(blockedPdf.code, 'unsupported_pdf');
}

console.log('node extension unit checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node unit tests failed:\n{proc.stdout}\n{proc.stderr}"
    assert "node extension unit checks passed" in proc.stdout


def test_weave_controls_and_service_worker_races_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const { bindWeaveControls } = await importLocal('packages/ui/static/js/lib/weave-controls.js');

{
  const makeButton = (dataset) => {
    const classes = new Set();
    const listeners = new Map();
    return {
      dataset,
      classList: {
        toggle(cls, force) { force ? classes.add(cls) : classes.delete(cls); },
        remove(cls) { classes.delete(cls); },
        contains(cls) { return classes.has(cls); },
      },
      addEventListener(evt, fn) { listeners.set(evt, fn); },
      trigger(evt) { return listeners.get(evt)?.(); },
    };
  };

  const levelA = makeButton({ level: 'A2' });
  const levelB = makeButton({ level: 'B2' });
  const amountBtn = makeButton({ amount: '0.25' });
  const previewEl = { textContent: '' };
  const ratioLabel = { textContent: '' };
  const sliderListeners = new Map();
  const sliderEl = {
    value: '35',
    addEventListener(evt, fn) { sliderListeners.set(evt, fn); },
    trigger(evt) { return sliderListeners.get(evt)?.(); },
  };

  const fakeRoot = {
    querySelector(sel) {
      if (sel === '#import-preview') return previewEl;
      if (sel === '#ratio-value') return ratioLabel;
      if (sel === '#import-ratio') return sliderEl;
      return null;
    },
    querySelectorAll(sel) {
      if (sel === '[data-level]') return [levelA, levelB];
      if (sel === '[data-amount]') return [amountBtn];
      if (sel === '[data-weave]') return [];
      return [];
    },
  };

  const deferred = [];
  const fetchPreview = (body) => new Promise((resolve) => {
    deferred.push({ body, resolve });
  });

  const changes = [];
  const choice = { level: 'auto', ratio: null, weave: 'chunk' };
  const options = {
    levels: [
      { code: 'A2', suggested_ratio: 0.25 },
      { code: 'B2', suggested_ratio: 0.55 },
    ],
    weaves: [],
  };

  bindWeaveControls(fakeRoot, options, choice, {
    fetchPreview,
    onChange: (c) => changes.push({ ...c }),
  });

  assert.equal(changes.length, 0);
  assert.equal(deferred.length, 1);

  levelA.trigger('click');
  assert.equal(changes.length, 1);
  assert.equal(changes[0].level, 'A2');
  assert.equal(changes[0].ratio, 0.25);
  assert.equal(deferred.length, 2);

  levelB.trigger('click');
  assert.equal(changes.length, 2);
  assert.equal(changes[1].level, 'B2');
  assert.equal(changes[1].ratio, 0.55);
  assert.equal(deferred.length, 3);

  deferred[2].resolve({ description: 'B2 preview', ratio: 0.55 });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(previewEl.textContent, 'B2 preview');
  assert.equal(ratioLabel.textContent, '55%');
  assert.equal(sliderEl.value, 55);

  deferred[1].resolve({ description: 'STALE A2 preview', ratio: 0.25 });
  deferred[0].resolve({ description: 'STALE initial preview', ratio: 0.35 });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(previewEl.textContent, 'B2 preview');
  assert.equal(ratioLabel.textContent, '55%');
  assert.equal(sliderEl.value, 55);
}

{
  const storage = {};
  const notifications = [];
  const badge = { text: '', color: '' };
  const alarms = new Set();
  const listeners = { message: null, contextMenu: null };

  globalThis.chrome = {
    storage: {
      local: {
        async get(keys) {
          const out = {};
          const list = Array.isArray(keys) ? keys : [keys];
          for (const k of list) {
            if (k in storage) out[k] = structuredClone(storage[k]);
          }
          return out;
        },
        async set(values) {
          for (const [k, v] of Object.entries(values)) {
            storage[k] = structuredClone(v);
          }
        },
      },
    },
    alarms: {
      async create(name) { alarms.add(name); },
      async clear(name) { alarms.delete(name); },
      onAlarm: { addListener() {} },
    },
    action: {
      async setBadgeBackgroundColor({ color }) { badge.color = color; },
      async setBadgeText({ text }) { badge.text = text; },
    },
    notifications: {
      async create(id, opts) { notifications.push({ id, ...opts }); },
      onClicked: { addListener() {} },
    },
    runtime: {
      getURL(p) { return `chrome-extension://test/${p}`; },
      onInstalled: { addListener() {} },
      onStartup: { addListener() {} },
      onMessage: { addListener(fn) { listeners.message = fn; } },
    },
    contextMenus: {
      removeAll(cb) { cb?.(); },
      create() {},
      onClicked: { addListener(fn) { listeners.contextMenu = fn; } },
    },
    tabs: {
      async create() {},
    },
    scripting: {
      async executeScript() { return [{ result: { ok: false, reason: 'unused' } }]; },
    },
  };

  let fetchHandler = async () => { throw new Error('unhandled fetch'); };
  globalThis.fetch = (url, init) => fetchHandler(url, init);

  await importLocal('packages/extension/service-worker.js');
  assert.equal(typeof listeners.message, 'function');

  const sendMsg = (msg) => new Promise((resolve) => {
    listeners.message(msg, {}, resolve);
  });

  await sendMsg({
    action: 'trackJob',
    job: { id: 'job-1', status: 'running', title: 'First', created_at: 100 },
    baseUrl: 'http://127.0.0.1:8787',
  });
  await sendMsg({
    action: 'trackJob',
    job: { id: 'job-2', status: 'running', title: 'Second', created_at: 101 },
    baseUrl: 'http://127.0.0.1:8787',
  });
  storage['diglota.badgeFlag'] = 'done';

  let releasePoll;
  const pollGate = new Promise((r) => { releasePoll = r; });
  let pollFetchStarted = 0;
  let allStartedResolve;
  const allStarted = new Promise((r) => { allStartedResolve = r; });

  fetchHandler = async (url, init) => {
    if (init && init.method === 'DELETE' && url.includes('/api/jobs/job-2')) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ ok: true }),
      };
    }
    if (url.includes('/api/jobs/job-1') || url.includes('/api/jobs/job-2')) {
      pollFetchStarted += 1;
      if (pollFetchStarted >= 2) allStartedResolve();
      await pollGate;
      const id = url.includes('job-1') ? 'job-1' : 'job-2';
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ id, status: 'running', title: id === 'job-1' ? 'First' : 'Second' }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const pollPromise = sendMsg({ action: 'pollNow' });
  await allStarted;

  await sendMsg({
    action: 'trackJob',
    job: { id: 'job-3', status: 'queued', title: 'Third', created_at: 102 },
    baseUrl: 'http://127.0.0.1:8787',
  });
  await sendMsg({ action: 'dismissJob', jobId: 'job-2' });
  await sendMsg({ action: 'clearBadge' });

  releasePoll();
  const pollRes = await pollPromise;
  assert.equal(pollRes.ok, true);
  const jobIds = pollRes.jobs.map((j) => j.id).sort();
  assert.deepEqual(jobIds, ['job-1', 'job-3'], 'dismissed job-2 must not resurrect and new job-3 must survive');
  assert.equal(storage['diglota.badgeFlag'], '', 'cleared badgeFlag must not be reverted by poll');

  notifications.length = 0;
  let releaseDone;
  const doneGate = new Promise((r) => { releaseDone = r; });
  fetchHandler = async (url) => {
    await doneGate;
    if (url.includes('/api/jobs/job-1')) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ id: 'job-1', status: 'done', title: 'First', result: { slug: 'first', words: 120 } }),
      };
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ id: 'job-3', status: 'running', title: 'Third' }),
    };
  };

  const p1 = sendMsg({ action: 'pollNow' });
  const p2 = sendMsg({ action: 'pollNow' });
  await new Promise((r) => setTimeout(r, 20));
  releaseDone();
  await Promise.all([p1, p2]);
  const readyNotifs = notifications.filter((n) => n.id === 'diglota-job:job-1');
  assert.equal(readyNotifs.length, 1, `expected exactly 1 notification, got ${readyNotifs.length}`);

  const cancelCalls = [];
  fetchHandler = async (url, init) => {
    if (init?.method === 'POST' && url.endsWith('/cancel')) {
      cancelCalls.push(url);
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }) };
    }
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ id: 'job-3', status: 'cancelled', title: 'Third' }),
    };
  };
  const cancelRes = await sendMsg({
    action: 'cancelJob',
    jobId: 'job-3',
    baseUrl: 'http://127.0.0.1:18787',
  });
  assert.equal(cancelRes.ok, true);
  assert.deepEqual(cancelCalls, ['http://127.0.0.1:8787/api/jobs/job-3/cancel']);

  notifications.length = 0;
  let postedImportBody = null;
  fetchHandler = async (url, init) => {
    if (url.endsWith('/api/status')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ app: 'diglota', weave_ready: true, language: { target: { name: 'Spanish' } } }),
      };
    }
    if (url.endsWith('/api/import') && init?.method === 'POST') {
      postedImportBody = JSON.parse(init.body);
      return { ok: true, status: 200, text: async () => JSON.stringify({ job_id: 'ctx-job-1', status: 'queued' }) };
    }
    if (url.endsWith('/api/jobs/ctx-job-1')) {
      throw new Error('transient network blip');
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  await listeners.contextMenu(
    { menuItemId: 'diglota-weave-selection', selectionText: 'W'.repeat(500500) },
    { id: 1, url: `https://example.com/a?q=${'z'.repeat(2500)}`, title: 'H'.repeat(500) },
  );
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(postedImportBody);
  assert.equal(postedImportBody.text.length, 480000);
  assert.equal(postedImportBody.title_hint.length, 400);
  assert.equal(postedImportBody.source_url, 'https://example.com/a');
  const trackedCtx = (storage['diglota.jobs'] || []).find((j) => j.id === 'ctx-job-1');
  assert.ok(trackedCtx, 'queued job must be tracked even if GET /api/jobs/:id fails');
  assert.equal(notifications.some((n) => n.id.startsWith('diglota-submit-err:')), false);
  assert.equal(notifications.some((n) => n.id === 'diglota-started:ctx-job-1'), true);
}

console.log('node race and concurrency checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node race tests failed:\n{proc.stdout}\n{proc.stderr}"
    assert "node race and concurrency checks passed" in proc.stdout


def test_popup_races_and_error_handling_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

function makeNode(id = '', extra = {}) {
  const classes = new Set();
  const listeners = new Map();
  return {
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    dataset: { ...(extra.dataset || {}) },
    classList: {
      toggle(cls, force) { force ? classes.add(cls) : classes.delete(cls); },
      remove(cls) { classes.delete(cls); },
      contains(cls) { return classes.has(cls); },
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    async trigger(evt, eventObj) {
      const fns = listeners.get(evt) || [];
      for (const fn of fns) {
        await fn(eventObj || { target: this });
      }
    },
    scrollIntoView() {},
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    ...extra,
  };
}

const byId = new Map();
for (const id of [
  'btn-theme', 'btn-options', 'btn-offline-options', 'btn-retry',
  'btn-open-app-settings', 'btn-open-library', 'btn-switch-edit', 'btn-submit',
  'status-pill', 'status-text', 'offline-panel', 'llm-warning',
  'capture-section', 'weave-section', 'jobs-section', 'jobs-error',
  'capture-loading', 'capture-error', 'capture-error-text', 'capture-ready',
  'clip-title', 'clip-meta', 'clip-warnings', 'excerpt-box', 'clip-excerpt',
  'edit-text-field', 'clip-text', 'submit-error', 'weave-controls-host',
]) {
  byId.set(id, makeNode(id));
}
byId.get('btn-submit').textContent = 'Weave & save to Diglota';

const modePage = makeNode('', { dataset: { mode: 'page' } });
const modeSel = makeNode('', { dataset: { mode: 'selection' } });
const modeEdit = makeNode('', { dataset: { mode: 'edit' } });
const modeChips = makeNode('mode-chips', {
  querySelector(sel) {
    if (sel === '[data-mode="selection"]') return modeSel;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === '[data-mode]') return [modePage, modeSel, modeEdit];
    return [];
  },
});
byId.set('mode-chips', modeChips);

let cancelButtons = [];
const jobsList = makeNode('jobs-list', {
  querySelectorAll(sel) {
    if (sel === '[data-job-cancel]') return cancelButtons;
    return [];
  },
});
Object.defineProperty(jobsList, 'innerHTML', {
  get() { return this._html || ''; },
  set(val) {
    this._html = val;
    cancelButtons = [];
    const matches = [...String(val).matchAll(/data-job-cancel="([^"]+)"/g)];
    for (const m of matches) {
      const card = { dataset: { jobId: m[1] } };
      cancelButtons.push(makeNode('', {
        dataset: { jobCancel: m[1] },
        closest(sel) { return sel === '[data-job-id]' ? card : null; },
      }));
    }
  },
});
byId.set('jobs-list', jobsList);

globalThis.document = {
  documentElement: { dataset: {} },
  querySelector(sel) {
    if (sel.startsWith('#')) return byId.get(sel.slice(1)) || null;
    return null;
  },
  querySelectorAll() { return []; },
};
const windowListeners = new Map();
globalThis.window = {
  matchMedia: () => ({ matches: false }),
  addEventListener(evt, fn) {
    if (!windowListeners.has(evt)) windowListeners.set(evt, []);
    windowListeners.get(evt).push(fn);
  },
};

const bgCalls = [];
let storedJobs = [
  { id: 'old-job', status: 'running', title: 'Old Job', baseUrl: 'http://127.0.0.1:8787', created_at: 50 },
];
let cancelShouldFail = true;

globalThis.chrome = {
  storage: {
    local: {
      async get() { return {}; },
      async set() {},
    },
  },
  tabs: {
    async query() { return [{ id: 1, url: 'https://example.com/post' }]; },
  },
  scripting: {
    async executeScript() {
      return [{
        result: {
          ok: true,
          url: 'https://example.com/post',
          title: 'Raw Browser Tab Title | Site',
          html: '<html><head><meta property="og:title" content="Clean OG Title"></head><body><p>Body text.</p></body></html>',
          selectionText: '',
          fallbackText: '',
        },
      }];
    },
  },
  runtime: {
    openOptionsPage() {},
    async sendMessage(msg) {
      bgCalls.push(msg);
      if (msg.action === 'getState') {
        return { ok: true, jobs: storedJobs, choice: { level: 'auto', ratio: null, weave: 'chunk' } };
      }
      if (msg.action === 'discover') {
        return {
          ok: true,
          baseUrl: 'http://127.0.0.1:18787',
          status: { app: 'diglota', mode: 'desktop', weave_ready: true, language: { base: { code: 'en' }, target: { code: 'es', name: 'Spanish' } } },
        };
      }
      if (msg.action === 'pollNow') {
        return { ok: true, jobs: storedJobs };
      }
      if (msg.action === 'trackJob') {
        storedJobs = [msg.job, ...storedJobs.filter((j) => j.id !== msg.job.id)];
        return { ok: true, jobs: storedJobs };
      }
      if (msg.action === 'cancelJob') {
        if (cancelShouldFail) {
          return { ok: false, error: 'Server unreachable' };
        }
        return { ok: true, jobs: [] };
      }
      return { ok: true };
    },
  },
};

const inspectCalls = [];
let secondInspectDeferred = null;
let secondInspectSignal = null;

globalThis.fetch = async (url, init) => {
  if (url.endsWith('/api/import/options')) {
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        default_level: 'B1',
        levels: [{ code: 'auto', name: 'Auto', grammar: '', suggested_ratio: 0.35 }],
        amounts: [],
        weaves: [],
      }),
    };
  }
  if (url.endsWith('/api/import/preview')) {
    return { ok: true, status: 200, text: async () => JSON.stringify({ description: 'Preview', ratio: 0.35 }) };
  }
  if (url.endsWith('/api/import/inspect')) {
    const parsed = JSON.parse(init.body);
    inspectCalls.push(parsed);
    if (inspectCalls.length === 1) {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          ok: true,
          title: 'Clean OG Title',
          words: 120,
          paragraphs: 2,
          plain_text: 'Extracted page body.',
          excerpt: 'Extracted page body.',
        }),
      };
    }
    secondInspectSignal = init.signal;
    return new Promise((resolve) => {
      secondInspectDeferred = () => resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          ok: true,
          title: 'STALE TITLE',
          words: 999,
          paragraphs: 9,
          plain_text: 'STALE OVERWRITE TEXT',
        }),
      });
    });
  }
  if (url.endsWith('/api/import') && init?.method === 'POST') {
    return { ok: true, status: 200, text: async () => JSON.stringify({ job_id: 'popup-job-1', status: 'queued' }) };
  }
  if (url.endsWith('/api/jobs/popup-job-1')) {
    throw new Error('transient GET 503');
  }
  throw new Error(`Unexpected fetch: ${url}`);
};

await importLocal('packages/extension/popup.js');
await new Promise((r) => setTimeout(r, 40));

assert.equal(inspectCalls.length, 1);
assert.equal(inspectCalls[0].title_hint, null);
assert.equal(byId.get('clip-title').value, 'Clean OG Title');

assert.equal(cancelButtons.length, 1);
await cancelButtons[0].trigger('click');
const cancelMsg = bgCalls.find((m) => m.action === 'cancelJob');
assert.equal(cancelMsg.baseUrl, 'http://127.0.0.1:8787');
assert.equal(cancelButtons[0].disabled, false);
assert.equal(byId.get('jobs-error').hidden, false);
assert.equal(byId.get('jobs-error').textContent, 'Server unreachable');

await byId.get('btn-submit').trigger('click');
await new Promise((r) => setTimeout(r, 30));
const trackCall = bgCalls.find((m) => m.action === 'trackJob' && m.job?.id === 'popup-job-1');
assert.ok(trackCall, 'stub job must be tracked immediately after POST /api/import');
assert.equal(byId.get('btn-submit').textContent, 'Queued in Diglota');
assert.equal(byId.get('submit-error').hidden, true);

await modePage.trigger('click');
await new Promise((r) => setTimeout(r, 10));
assert.equal(inspectCalls.length, 2);
await modeEdit.trigger('click');
assert.equal(secondInspectSignal?.aborted, true, 'switching mode must abort prior inspect');
byId.get('clip-text').value = 'My custom edited text';
await byId.get('clip-text').trigger('input');
assert.equal(byId.get('btn-submit').textContent, 'Weave & save to Diglota');
assert.equal(byId.get('btn-submit').disabled, false);

secondInspectDeferred();
await new Promise((r) => setTimeout(r, 20));
assert.equal(byId.get('clip-text').value, 'My custom edited text');
assert.match(byId.get('clip-meta').textContent, /\(edited\)/);

for (const fn of windowListeners.get('unload') || []) fn();
console.log('node popup checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Node popup tests failed:\n{proc.stdout}\n{proc.stderr}"
    assert "node popup checks passed" in proc.stdout


def test_build_extension_module_importable(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import pathlib, tools.build_extension as m; "
                f"archive = m.build_extension_zip(pathlib.Path({str(tmp_path)!r})); "
                "assert archive.is_file() and archive.stat().st_size > 0; "
                "print(archive.name)"
            ),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"python -m tools.build_extension import failed:\n{proc.stdout}\n{proc.stderr}"
    assert "diglota-extension-" in proc.stdout


def test_manifest_has_firefox_background_scripts_and_browser_builds(tmp_path: Path) -> None:
    import zipfile

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.build_extension import build_extension_zip

    manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
    bg = manifest["background"]
    assert bg["service_worker"] == "service-worker.js"
    assert bg["scripts"] == ["service-worker.js"]

    chrome_zip = build_extension_zip(tmp_path, browser="chrome")
    firefox_zip = build_extension_zip(tmp_path, browser="firefox")
    assert chrome_zip.name.endswith("-chrome.zip")
    assert firefox_zip.name.endswith("-firefox.zip")

    with zipfile.ZipFile(chrome_zip, "r") as zf:
        chrome_names = set(zf.namelist())
        assert "README.md" not in chrome_names
        assert not any(name.lower().endswith(".md") for name in chrome_names)
        chrome_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert chrome_manifest["background"]["service_worker"] == "service-worker.js"
        assert "scripts" not in chrome_manifest["background"]

    with zipfile.ZipFile(firefox_zip, "r") as zf:
        ff_names = set(zf.namelist())
        assert "README.md" not in ff_names
        assert not any(name.lower().endswith(".md") for name in ff_names)
        ff_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert ff_manifest["background"]["scripts"] == ["service-worker.js"]
        assert "service_worker" not in ff_manifest["background"]


def test_build_extension_rejects_missing_manifest_path_and_unsafe_csp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import tools.build_extension as build_ext

    # Create a minimal staged extension directory with a README.md and valid files
    fake_ext = tmp_path / "ext"
    (fake_ext / "icons").mkdir(parents=True)
    (fake_ext / "service-worker.js").write_text("console.log('ok');\n", encoding="utf-8")
    (fake_ext / "popup.html").write_text("<html></html>\n", encoding="utf-8")
    (fake_ext / "README.md").write_text("# Docs\n", encoding="utf-8")
    (fake_ext / "NOTES.md").write_text("# Notes\n", encoding="utf-8")

    monkeypatch.setattr(build_ext, "EXT_DIR", fake_ext)
    monkeypatch.setattr(build_ext, "check_assets", lambda: [])

    # 1. Missing manifest asset path fails before writing any archive
    missing_manifest = {
        "manifest_version": 3,
        "name": "Test",
        "version": "1.0.0",
        "background": {"service_worker": "service-worker.js"},
        "action": {"default_popup": "missing-popup.html"},
    }
    (fake_ext / "manifest.json").write_text(json.dumps(missing_manifest), encoding="utf-8")
    out_missing = tmp_path / "out_missing"
    with pytest.raises(ValueError, match=r"missing-popup\.html"):
        build_ext.build_extension_zip(out_missing, browser="chrome")
    assert not list(out_missing.glob("*.zip"))

    # 2. Unsafe CSP directive fails before writing any archive
    unsafe_csp_manifest = {
        "manifest_version": 3,
        "name": "Test",
        "version": "1.0.0",
        "background": {"service_worker": "service-worker.js"},
        "action": {"default_popup": "popup.html"},
        "content_security_policy": {
            "extension_pages": "script-src 'self' 'unsafe-eval'; object-src 'self'",
        },
    }
    (fake_ext / "manifest.json").write_text(json.dumps(unsafe_csp_manifest), encoding="utf-8")
    out_csp = tmp_path / "out_csp"
    with pytest.raises(ValueError, match="unsafe-eval"):
        build_ext.build_extension_zip(out_csp, browser="chrome")
    assert not list(out_csp.glob("*.zip"))

    # 3. Valid manifest succeeds and excludes README.md and NOTES.md
    import zipfile

    valid_manifest = {
        "manifest_version": 3,
        "name": "Test",
        "version": "1.0.0",
        "background": {"service_worker": "service-worker.js"},
        "action": {"default_popup": "popup.html"},
        "content_security_policy": {
            "extension_pages": "script-src 'self'; object-src 'self'",
        },
    }
    (fake_ext / "manifest.json").write_text(json.dumps(valid_manifest), encoding="utf-8")
    out_ok = tmp_path / "out_ok"
    archive = build_ext.build_extension_zip(out_ok, browser="chrome")
    with zipfile.ZipFile(archive, "r") as zf:
        names = set(zf.namelist())
        assert "README.md" not in names
        assert "NOTES.md" not in names
        assert "service-worker.js" in names
        assert "popup.html" in names


def test_build_extension_rejects_unexpected_files_and_missing_html_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import tools.build_extension as build_ext

    # 0. Real extension passes --check cleanly
    assert build_ext.main(["--check"]) == 0

    fake_ext = tmp_path / "ext"
    (fake_ext / "vendor").mkdir(parents=True)
    (fake_ext / "service-worker.js").write_text("console.log('ok');\n", encoding="utf-8")
    (fake_ext / "popup.js").write_text("console.log('popup');\n", encoding="utf-8")
    (fake_ext / "popup.css").write_text("body {}\n", encoding="utf-8")
    (fake_ext / "options.js").write_text("console.log('options');\n", encoding="utf-8")
    (fake_ext / "vendor" / "tokens.css").write_text(":root {}\n", encoding="utf-8")
    (fake_ext / "popup.html").write_text(
        '<html><head><link rel="stylesheet" href="popup.css"></head>'
        '<body><script type="module" src="popup.js"></script></body></html>\n',
        encoding="utf-8",
    )
    (fake_ext / "options.html").write_text(
        '<html><head><link rel="stylesheet" href="vendor/tokens.css"></head>'
        '<body><script type="module" src="options.js"></script></body></html>\n',
        encoding="utf-8",
    )
    manifest = {
        "manifest_version": 3,
        "name": "Test",
        "version": "1.0.0",
        "background": {"service_worker": "service-worker.js"},
        "action": {"default_popup": "popup.html"},
        "options_ui": {"page": "options.html"},
    }
    (fake_ext / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    monkeypatch.setattr(build_ext, "EXT_DIR", fake_ext)
    monkeypatch.setattr(build_ext, "check_assets", lambda: [])

    # Baseline valid build succeeds
    assert build_ext.build_extension_zip(tmp_path / "out_valid", browser="chrome").is_file()

    # 1. Unexpected unallowlisted file fails the build
    stray = fake_ext / "stray-debug.js"
    stray.write_text("console.log('stray');\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"(?s)Unexpected unallowlisted file.*stray-debug\.js"):
        build_ext.build_extension_zip(tmp_path / "out_stray", browser="chrome")
    stray.unlink()

    # 2. Missing <script> target in popup.html fails the build
    (fake_ext / "popup.html").write_text(
        '<html><body><script type="module" src="missing-popup.js"></script></body></html>\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"popup\.html <script src>.*missing-popup\.js"):
        build_ext.build_extension_zip(tmp_path / "out_bad_script", browser="chrome")
    (fake_ext / "popup.html").write_text("<html></html>\n", encoding="utf-8")

    # 3. Missing <link> or <img> target in options.html fails the build
    (fake_ext / "options.html").write_text(
        '<html><head><link rel="stylesheet" href="vendor/missing.css"></head>'
        '<body><img src="vendor/brand/missing.svg"></body></html>\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"options\.html <link href>.*vendor/missing\.css"):
        build_ext.build_extension_zip(tmp_path / "out_bad_link", browser="chrome")


def test_wave5b_job_card_and_server_origin_refused_in_node() -> None:
    node = _require_node()
    script = """
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const importLocal = (rel) => import(pathToFileURL(path.resolve(rel)).href);
const { renderJobCardHtml } = await importLocal('packages/ui/static/js/lib/job-card.js');
const { probeServer, discoverServer } = await importLocal('packages/extension/lib/server.js');

// 1. Job card title-qualified aria-labels (HTML escaped) + fallback
const runningHtml = renderJobCardHtml({
  id: 'j1',
  status: 'running',
  title: 'Reading "A & B"',
  step: 'Weaving',
});
assert.match(runningHtml, /aria-label="Stop Reading &quot;A &amp; B&quot;"/);

const fallbackHtml = renderJobCardHtml({
  id: 'j2',
  status: 'failed',
  title: '   ',
  error: 'E'.repeat(260),
  retryable: true,
  retry_params: { url: 'https://example.com/a' },
}, { showDismiss: true, showRecovery: true });
assert.match(fallbackHtml, /aria-label="Dismiss this job"/);
assert.ok(fallbackHtml.includes('E'.repeat(260)), 'failed error text must not be truncated at 200 chars');
assert.match(fallbackHtml, /data-job-retry="j2"/);
assert.match(fallbackHtml, /data-job-paste="j2"/);

const blocked403Html = renderJobCardHtml({
  id: 'j2b',
  status: 'failed',
  title: 'Paywalled Post',
  error: 'HTTP 403 Forbidden',
  error_code: 'http_403',
  status_code: 403,
  retryable: false,
  suggest_extension: true,
  retry_params: { url: 'https://example.com/blocked' },
}, { showDismiss: true, showRecovery: true });
assert.doesNotMatch(blocked403Html, /data-job-retry=/, 'non-retryable 403 job must not offer Retry');
assert.match(blocked403Html, /data-job-paste="j2b"/, 'blocked 403 job must offer Switch to Paste');

const retryNoParamsHtml = renderJobCardHtml({
  id: 'j2c',
  status: 'failed',
  title: 'Missing params',
  error: 'Transient failure',
  retryable: true,
  retry_params: null,
}, { showDismiss: true, showRecovery: true });
assert.doesNotMatch(retryNoParamsHtml, /data-job-retry=/, 'retryable job without retry_params must not offer Retry');

const popupHtml = renderJobCardHtml({
  id: 'j3',
  status: 'done',
  title: 'Le Monde',
  result: { slug: 'le-monde', words: 450, target_ratio: 0.25 },
}, { openLabel: 'Read it', targetLabel: 'French', showDismiss: true, showRecovery: true });
assert.match(popupHtml, /aria-label="Read it: Le Monde"/);
assert.match(popupHtml, /aria-label="Dismiss Le Monde"/);
assert.match(popupHtml, /25% French/);
assert.doesNotMatch(popupHtml, /data-job-retry/);
assert.doesNotMatch(popupHtml, /data-job-paste/);

const popupFailedHtml = renderJobCardHtml({
  id: 'j3-fail',
  status: 'failed',
  title: 'Le Monde',
  error: 'Upstream timeout',
  retryable: true,
  retry_params: { url: 'https://example.com/le-monde', text: 'Bonjour le monde' },
}, { openLabel: 'Read it', targetLabel: 'French', showDismiss: true, showRecovery: true });
assert.match(popupFailedHtml, /data-job-retry="j3-fail"/);
assert.match(popupFailedHtml, /data-job-paste="j3-fail"/);

// 2. probeServer + discoverServer propagate HTTP 403 extension origin refused
const fakeFetch = async (url) => {
  if (url.startsWith('http://127.0.0.1:8787')) {
    return {
      ok: false,
      status: 403,
      json: async () => ({ detail: 'Extension origin refused. Set DIGLOT_ALLOWED_EXTENSION_IDS.' }),
    };
  }
  throw new Error('ECONNREFUSED');
};
const probed = await probeServer('http://127.0.0.1:8787', { fetchImpl: fakeFetch });
assert.equal(probed.ok, false);
assert.equal(probed.code, 'origin_refused');
assert.equal(probed.httpStatus, 403);
assert.match(probed.error, /DIGLOT_ALLOWED_EXTENSION_IDS/);

const discovered = await discoverServer({ fetchImpl: fakeFetch });
assert.equal(discovered.ok, false);
assert.equal(discovered.code, 'origin_refused');
assert.match(discovered.error, /DIGLOT_ALLOWED_EXTENSION_IDS/);

console.log('wave5b job-card + server checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 5B node checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave5b job-card + server checks passed" in proc.stdout


def test_wave5b_popup_selection_threshold_fallback_and_a11y_in_node() -> None:
    node = _require_node()
    css_text = (
        (EXT_DIR / "vendor" / "components.css").read_text(encoding="utf-8")
        + "\n"
        + (EXT_DIR / "popup.css").read_text(encoding="utf-8")
    )
    assert ":focus-visible" in css_text
    assert "min-height: 24px" in css_text

    script = """
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const importLocal = (rel) => import(pathToFileURL(path.resolve(rel)).href);

function makeEl(id = '', dataset = {}) {
  const listeners = new Map();
  const classes = new Set();
  const attrs = new Map();
  return {
    id,
    dataset: { ...dataset },
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async trigger(type, event = {}) {
      for (const fn of listeners.get(type) || []) {
        await fn({ target: this, ...event });
      }
    },
    querySelectorAll: () => [],
    querySelector: () => null,
    scrollIntoView: () => {},
  };
}

const byId = new Map();
for (const id of [
  'status-pill', 'status-text', 'btn-theme', 'btn-options', 'btn-offline-options',
  'btn-retry', 'btn-open-app-settings', 'btn-open-library', 'btn-switch-edit',
  'btn-submit', 'offline-panel', 'offline-title', 'offline-desc', 'llm-warning',
  'capture-section', 'weave-section', 'jobs-section', 'jobs-list', 'jobs-error',
  'capture-loading', 'capture-error', 'capture-error-text', 'capture-ready',
  'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch', 'excerpt-box',
  'clip-excerpt', 'edit-text-field', 'clip-text', 'weave-controls-host',
  'submit-error', 'mode-chips', 'clip-pair-row', 'clip-pair-select',
]) {
  byId.set(id, makeEl(id));
}
const modePage = makeEl('', { mode: 'page' });
const modeSel = makeEl('', { mode: 'selection' });
const modeEdit = makeEl('', { mode: 'edit' });
byId.get('mode-chips').querySelectorAll = (sel) => (sel === '[data-mode]' ? [modePage, modeSel, modeEdit] : []);
byId.get('mode-chips').querySelector = (sel) => (sel === '[data-mode="selection"]' ? modeSel : null);

globalThis.document = {
  documentElement: { dataset: {} },
  querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
  querySelectorAll: () => [],
};
const windowListeners = new Map();
globalThis.window = {
  matchMedia: () => ({ matches: false }),
  addEventListener: (type, fn) => {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
};

const importPayloads = [];
globalThis.chrome = {
  storage: {
    local: {
      get: async () => ({}),
      set: async () => {},
    },
  },
  tabs: {
    query: async () => [{ id: 1, url: 'https://example.com/fallback', title: 'Fallback Page' }],
  },
  scripting: {
    executeScript: async () => [{
      result: {
        ok: true,
        url: 'https://example.com/fallback',
        title: 'Fallback Page',
        html: null,
        fallbackText: 'Word '.repeat(160).trim(),
        selectionText: 'Too short selection with ten words only right here now.',
      },
    }],
  },
  runtime: {
    openOptionsPage: () => {},
    sendMessage: async (msg) => {
      if (msg.action === 'getState') return { ok: true, jobs: [], choice: {} };
      if (msg.action === 'discover') {
        return {
          ok: true,
          baseUrl: 'http://127.0.0.1:8787',
          status: {
            app: 'diglota',
            mode: 'web',
            weave_ready: true,
            active_pair: 'en-es',
            language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
            languages: [
              { id: 'en-es', label: 'English -> Spanish', base: { code: 'en' }, target: { code: 'es', name: 'Spanish' } },
              { id: 'en-fr', label: 'English -> French', base: { code: 'en' }, target: { code: 'fr', name: 'French' } },
            ],
          },
        };
      }
      if (msg.action === 'pollNow') return { ok: true, jobs: [] };
      if (msg.action === 'trackJob') return { ok: true, jobs: [msg.job] };
      return { ok: true };
    },
  },
};

globalThis.fetch = async (url, init) => {
  if (url.endsWith('/api/import/options')) {
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        default_level: 'B1',
        levels: [{ code: 'auto', name: 'Auto', grammar: '', suggested_ratio: 0.35 }],
        amounts: [],
        weaves: [],
      }),
    };
  }
  if (url.endsWith('/api/import/inspect')) {
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        ok: true,
        title: 'Fallback Page',
        words: 160,
        paragraphs: 1,
        lang: 'fr',
        plain_text: 'Word '.repeat(160).trim(),
        excerpt: 'Word Word Word',
      }),
    };
  }
  if (url.endsWith('/api/import') && init?.method === 'POST') {
    importPayloads.push(JSON.parse(init.body));
    return { ok: true, status: 200, text: async () => JSON.stringify({ job_id: 'fb-1', status: 'queued' }) };
  }
  if (url.endsWith('/api/jobs/fb-1')) {
    return { ok: true, status: 200, text: async () => JSON.stringify({ id: 'fb-1', status: 'running', title: 'Fallback Page' }) };
  }
  throw new Error(`Unexpected fetch: ${url}`);
};

await importLocal('packages/extension/popup.js');
await new Promise((r) => setTimeout(r, 40));

// Short selection (<120 words) must aria-disable Selection mode (preserving focus) and stay on Page mode
assert.equal(modeSel.getAttribute('aria-disabled'), 'true');
assert.equal(modeSel.disabled, false);
assert.equal(modePage.classList.contains('active'), true);

// Theme button aria-label must match visible theme label
assert.equal(byId.get('btn-theme').getAttribute('aria-label'), 'Paper, cycle theme');
await byId.get('btn-theme').trigger('click');
assert.equal(byId.get('btn-theme').getAttribute('aria-label'), 'Sepia, cycle theme');

// Language mismatch banner must show non-blocking warning (fr vs en)
assert.equal(byId.get('clip-lang-mismatch').hidden, false);
assert.equal(byId.get('btn-submit').disabled, false);

// Submitting page mode with html: null & fallbackText must submit text: fallbackText
await byId.get('btn-submit').trigger('click');
await new Promise((r) => setTimeout(r, 30));
assert.equal(importPayloads.length, 1);
assert.ok(importPayloads[0].text && importPayloads[0].text.startsWith('Word Word'));
assert.equal(importPayloads[0].html, undefined);

for (const fn of windowListeners.get('unload') || []) fn();
console.log('wave5b popup checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 5B popup node checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave5b popup checks passed" in proc.stdout


def test_wave6c_discovery_fast_path_and_abort_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const importLocal = (rel) => import(pathToFileURL(path.resolve(rel)).href);
const { discoverServer, DEFAULT_CANDIDATE_URLS } = await importLocal('packages/extension/lib/server.js');

// 1. Healthy lastBaseUrl fast-path: only 1 fetch call, skips all 6 DEFAULT_CANDIDATE_URLS
{
  const seenUrls = [];
  const res = await discoverServer({
    lastBaseUrl: 'http://127.0.0.1:18789',
    fetchImpl: async (url) => {
      seenUrls.push(url);
      if (url === 'http://127.0.0.1:18789/api/status') {
        return { ok: true, status: 200, json: async () => ({ app: 'diglota', mode: 'desktop' }) };
      }
      throw new Error(`Should not have probed ${url}`);
    },
  });
  assert.equal(res.ok, true);
  assert.equal(res.baseUrl, 'http://127.0.0.1:18789');
  assert.deepEqual(seenUrls, ['http://127.0.0.1:18789/api/status']);
}

// 2. Fallback probing resolves on first healthy candidate and aborts remaining stalled probes
{
  const signalsByUrl = new Map();
  const started = Date.now();
  const res = await discoverServer({
    timeoutMs: 800,
    fetchImpl: (url, init) => {
      signalsByUrl.set(url, init?.signal);
      if (url === 'http://127.0.0.1:18788/api/status') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ app: 'diglota', mode: 'desktop' }),
        });
      }
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          const err = new Error('Aborted');
          err.name = 'AbortError';
          reject(err);
        }, { once: true });
      });
    },
  });
  const elapsed = Date.now() - started;
  assert.equal(res.ok, true);
  assert.equal(res.baseUrl, 'http://127.0.0.1:18788');
  assert.ok(elapsed < 400, `Expected fast resolution before 800ms timeout, took ${elapsed}ms`);
  assert.equal(signalsByUrl.size, DEFAULT_CANDIDATE_URLS.length);
  for (const [url, sig] of signalsByUrl.entries()) {
    if (url !== 'http://127.0.0.1:18788/api/status') {
      assert.equal(sig?.aborted, true, `Expected stalled probe ${url} to be aborted`);
    }
  }
}

// 3. origin_refused precedence preserved across savedUrl, lastBaseUrl, and fallback candidates
{
  const resSavedRefused = await discoverServer({
    savedUrl: 'http://127.0.0.1:9999',
    lastBaseUrl: 'http://127.0.0.1:18787',
    fetchImpl: async (url) => {
      if (url === 'http://127.0.0.1:9999/api/status') {
        return {
          ok: false,
          status: 403,
          json: async () => ({ detail: 'Extension origin refused' }),
        };
      }
      throw new Error('ECONNREFUSED');
    },
  });
  assert.equal(resSavedRefused.ok, false);
  assert.equal(resSavedRefused.code, 'origin_refused');

  const resLastRefused = await discoverServer({
    lastBaseUrl: 'http://127.0.0.1:18790',
    fetchImpl: async (url) => {
      if (url === 'http://127.0.0.1:18790/api/status') {
        return {
          ok: false,
          status: 403,
          json: async () => ({ detail: 'Extension origin refused' }),
        };
      }
      throw new Error('ECONNREFUSED');
    },
  });
  assert.equal(resLastRefused.ok, false);
  assert.equal(resLastRefused.code, 'origin_refused');
}

// 4. service-worker.js discoverCurrentServer reads STORAGE_KEYS.lastBaseUrl and reuses fast path
{
  const storage = { 'diglota.lastBaseUrl': 'http://127.0.0.1:18790' };
  const listeners = { message: null };
  const swFetchUrls = [];

  globalThis.chrome = {
    storage: {
      local: {
        async get(keys) {
          const out = {};
          for (const k of Array.isArray(keys) ? keys : [keys]) {
            if (k in storage) out[k] = structuredClone(storage[k]);
          }
          return out;
        },
        async set(values) {
          Object.assign(storage, structuredClone(values));
        },
      },
    },
    alarms: { async create() {}, async clear() {}, onAlarm: { addListener() {} } },
    action: { async setBadgeBackgroundColor() {}, async setBadgeText() {} },
    notifications: { async create() {}, onClicked: { addListener() {} } },
    runtime: {
      getURL: (p) => `chrome-extension://test/${p}`,
      onInstalled: { addListener() {} },
      onStartup: { addListener() {} },
      onMessage: { addListener(fn) { listeners.message = fn; } },
    },
    contextMenus: { removeAll(cb) { cb?.(); }, create() {}, onClicked: { addListener() {} } },
    tabs: { async create() {} },
    scripting: { async executeScript() { return []; } },
  };
  globalThis.fetch = async (url) => {
    swFetchUrls.push(url);
    if (url === 'http://127.0.0.1:18790/api/status') {
      return { ok: true, status: 200, json: async () => ({ app: 'diglota', mode: 'desktop' }) };
    }
    throw new Error(`Unexpected SW probe: ${url}`);
  };

  await importLocal('packages/extension/service-worker.js');
  const sendMsg = (msg) => new Promise((resolve) => listeners.message(msg, {}, resolve));
  const discovered = await sendMsg({ action: 'discover' });
  assert.equal(discovered.ok, true);
  assert.equal(discovered.baseUrl, 'http://127.0.0.1:18790');
  assert.deepEqual(swFetchUrls, ['http://127.0.0.1:18790/api/status']);
}

console.log('wave6c discovery fast-path checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 6C discovery checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave6c discovery fast-path checks passed" in proc.stdout


def test_wave6c_popup_parallel_boot_and_a11y_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const importLocal = (rel) => import(pathToFileURL(path.resolve(rel)).href);

function makeEl(id = '', dataset = {}) {
  const listeners = new Map();
  const classes = new Set();
  const attrs = new Map();
  return {
    id,
    dataset: { ...dataset },
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    scrollCalls: [],
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type) || [];
      listeners.set(type, list.filter((f) => f !== fn));
    },
    async trigger(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: this, ...event });
      }
    },
    querySelectorAll: () => [],
    querySelector: () => null,
    scrollIntoView(opts) { this.scrollCalls.push(opts); },
  };
}

const byId = new Map();
for (const id of [
  'status-pill', 'status-text', 'btn-theme', 'btn-options', 'btn-offline-options',
  'btn-retry', 'btn-open-app-settings', 'btn-open-library', 'btn-switch-edit',
  'btn-submit', 'offline-panel', 'offline-title', 'offline-desc', 'llm-warning',
  'capture-section', 'weave-section', 'jobs-section', 'jobs-list', 'jobs-error',
  'capture-loading', 'capture-error', 'capture-error-text', 'capture-ready',
  'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch', 'excerpt-box',
  'clip-excerpt', 'edit-text-field', 'clip-text', 'weave-controls-host',
  'submit-error', 'mode-chips', 'clip-pair-row', 'clip-pair-select',
  'live-polite', 'live-assertive',
]) {
  byId.set(id, makeEl(id));
}
const modePage = makeEl('', { mode: 'page' });
const modeSel = makeEl('', { mode: 'selection' });
const modeEdit = makeEl('', { mode: 'edit' });
byId.get('mode-chips').querySelectorAll = (sel) => (sel === '[data-mode]' ? [modePage, modeSel, modeEdit] : []);
byId.get('mode-chips').querySelector = (sel) => (sel === '[data-mode="selection"]' ? modeSel : null);

globalThis.document = {
  body: {},
  documentElement: { dataset: {} },
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
  querySelectorAll: () => [],
};
const windowListeners = new Map();
globalThis.window = {
  matchMedia: (q) => ({ matches: q === '(prefers-reduced-motion: reduce)' }),
  addEventListener: (type, fn) => {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
};

const started = [];
let resolveTheme, resolveGetState, resolveDiscover, resolveOptions, resolvePollNow;
const themeGate = new Promise((r) => { resolveTheme = r; });
const getStateGate = new Promise((r) => { resolveGetState = r; });
const discoverGate = new Promise((r) => { resolveDiscover = r; });
const optionsGate = new Promise((r) => { resolveOptions = r; });
const pollNowGate = new Promise((r) => { resolvePollNow = r; });

let inspectCalls = 0;
let pollJobs = [];

globalThis.chrome = {
  storage: {
    local: {
      get: async () => {
        started.push('initTheme');
        await themeGate;
        return { 'diglota.theme': 'paper' };
      },
      set: async () => {},
    },
  },
  tabs: {
    query: async () => {
      started.push('captureActiveTab');
      return [{ id: 1, url: 'https://example.com/article', title: 'Parallel Article' }];
    },
  },
  scripting: {
    executeScript: async () => [{
      result: {
        ok: true,
        url: 'https://example.com/article',
        title: 'Parallel Article',
        html: '<html><body><p>Body text</p></body></html>',
        selectionText: '',
        fallbackText: '',
      },
    }],
  },
  runtime: {
    openOptionsPage: () => {},
    sendMessage: async (msg) => {
      if (msg.action === 'getState') {
        started.push('getState');
        await getStateGate;
        return { ok: true, jobs: pollJobs, choice: { level: 'B1', ratio: 0.4, weave: 'chunk' } };
      }
      if (msg.action === 'discover') {
        started.push('discover');
        await discoverGate;
        return {
          ok: true,
          baseUrl: 'http://127.0.0.1:8787',
          status: {
            app: 'diglota',
            mode: 'web',
            weave_ready: true,
            active_pair: 'en-es',
            language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
          },
        };
      }
      if (msg.action === 'pollNow') {
        started.push('pollNow');
        await pollNowGate;
        return { ok: true, jobs: pollJobs };
      }
      if (msg.action === 'trackJob') {
        pollJobs = [msg.job];
        return { ok: true, jobs: pollJobs };
      }
      return { ok: true };
    },
  },
};

globalThis.fetch = async (url, init) => {
  if (url.endsWith('/api/import/options')) {
    started.push('options');
    await optionsGate;
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        default_level: 'B1',
        levels: [{ code: 'B1', name: 'Intermediate', grammar: '', suggested_ratio: 0.4 }],
        amounts: [],
        weaves: [],
      }),
    };
  }
  if (url.endsWith('/api/import/preview')) {
    return { ok: true, status: 200, text: async () => JSON.stringify({ description: 'Preview', ratio: 0.4 }) };
  }
  if (url.endsWith('/api/import/inspect')) {
    inspectCalls += 1;
    started.push('inspect');
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        ok: true,
        title: 'Parallel Article',
        words: 200,
        paragraphs: 3,
        plain_text: 'Body text',
        excerpt: 'Body text',
      }),
    };
  }
  if (url.endsWith('/api/import') && init?.method === 'POST') {
    return { ok: true, status: 200, text: async () => JSON.stringify({ job_id: 'j-live', status: 'queued' }) };
  }
  if (url.endsWith('/api/jobs/j-live')) {
    return { ok: true, status: 200, text: async () => JSON.stringify({ id: 'j-live', status: 'failed', title: 'Parallel Article', error: 'Quota exceeded' }) };
  }
  throw new Error(`Unexpected fetch: ${url}`);
};

await importLocal('packages/extension/popup.js');
await new Promise((r) => setTimeout(r, 10));

// 1. All 4 startup tasks must start concurrently before discover resolves
assert.ok(started.includes('initTheme'), 'initTheme must start before discover resolves');
assert.ok(started.includes('getState'), 'getState must start before discover resolves');
assert.ok(started.includes('discover'), 'discover must start immediately');
assert.ok(started.includes('captureActiveTab'), 'captureActiveTab must start before discover resolves');

// 2. Resolving discover must trigger POST /api/import/inspect WITHOUT waiting for options or pollNow
resolveDiscover();
await new Promise((r) => setTimeout(r, 20));
assert.equal(inspectCalls, 1, 'POST /api/import/inspect must fire without waiting for /api/import/options or pollNow');
assert.ok(started.includes('options'), '/api/import/options must start right after discover');
assert.ok(started.includes('pollNow'), 'pollNow must start right after discover');

// Finish remaining boot gates
resolveTheme();
resolveGetState();
resolveOptions();
resolvePollNow();
await new Promise((r) => setTimeout(r, 25));
assert.ok(byId.get('weave-controls-host').innerHTML.includes('level-chips'), 'weave controls must render once options and getState resolve');

// 3. Submit with prefers-reduced-motion: reduce must use behavior: 'auto' and announce job transitions
await byId.get('btn-submit').trigger('click');
await new Promise((r) => setTimeout(r, 40));

const scrollCalls = byId.get('jobs-section').scrollCalls;
assert.equal(scrollCalls.length, 1);
assert.equal(scrollCalls[0].behavior, 'auto', 'reduced motion must use scrollIntoView behavior: auto');
assert.match(byId.get('live-polite').textContent, /Weaving started: Parallel Article/);
assert.match(byId.get('live-assertive').textContent, /Weaving failed: Parallel Article/);

// 4. Repeated identical status must not re-announce
byId.get('live-assertive').textContent = '';
await byId.get('btn-retry').trigger('click');
await new Promise((r) => setTimeout(r, 40));
assert.equal(byId.get('live-assertive').textContent, '', 'unchanged job status must not re-announce');

for (const fn of windowListeners.get('unload') || []) fn();
console.log('wave6c popup parallel boot + a11y checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 6C popup checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave6c popup parallel boot + a11y checks passed" in proc.stdout


def test_wave7c_diag_sync_glossary_retry_and_global_handlers() -> None:
    ui_diag = (UI_JS_DIR / "lib" / "diag.js").read_text(encoding="utf-8")
    ext_diag = (EXT_DIR / "vendor" / "diag.js").read_text(encoding="utf-8")
    assert ui_diag == ext_diag, "packages/extension/vendor/diag.js drifted from packages/ui/static/js/lib/diag.js"

    for rel, expected_scope in (
        ("packages/ui/static/js/main.js", "installGlobalErrorHandlers('ui')"),
        ("packages/extension/popup.js", "installGlobalErrorHandlers('extension-popup')"),
        ("packages/extension/service-worker.js", "installGlobalErrorHandlers('extension-sw')"),
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert expected_scope in src, f"missing {expected_scope} in {rel}"

    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const {
  logWarn,
  logError,
  getRecentErrors,
  clearRecentErrors,
  installGlobalErrorHandlers,
} = await importLocal('packages/ui/static/js/lib/diag.js');
const {
  ensureGlossary,
  preloadArticleGlossary,
  invalidateGlossary,
  localEntry,
} = await importLocal('packages/ui/static/js/lib/glossary-cache.js');

const warnLogs = [];
const errorLogs = [];
const origWarn = console.warn;
const origError = console.error;
console.warn = (...args) => warnLogs.push(args);
console.error = (...args) => errorLogs.push(args);

try {
  // 1. diag.js structured logging, sensitive-key stripping, and bounded buffer
  clearRecentErrors();
  logWarn('test', 'Transient issue', new Error('boom'), {
    slug: 'sample-lesson',
    text: 'SECRET_ARTICLE_BODY',
    selectionText: 'SECRET_SELECTION',
    token: 'SECRET_TOKEN',
  });
  const recent = getRecentErrors();
  assert.equal(recent.length, 1);
  assert.equal(recent[0].level, 'warn');
  assert.equal(recent[0].scope, 'test');
  assert.equal(recent[0].error.message, 'boom');
  assert.equal(recent[0].meta.slug, 'sample-lesson');
  assert.equal('text' in recent[0].meta, false, 'sensitive key text must be stripped');
  assert.equal('selectionText' in recent[0].meta, false, 'sensitive key selectionText must be stripped');
  assert.equal('token' in recent[0].meta, false, 'sensitive key token must be stripped');
  assert.match(String(warnLogs[0][0]), /^\[diglota\] \[test\] Transient issue$/);

  for (let i = 0; i < 60; i += 1) {
    logError('stress', `err-${i}`);
  }
  assert.equal(getRecentErrors().length, 50, 'recent error buffer must stay bounded at 50');

  // 2. installGlobalErrorHandlers captures error and unhandledrejection idempotently
  clearRecentErrors();
  const listeners = new Map();
  const fakeTarget = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type) || [];
      listeners.set(type, arr.filter((item) => item !== fn));
    },
  };
  const uninstall = installGlobalErrorHandlers('unit-scope', fakeTarget);
  installGlobalErrorHandlers('unit-scope', fakeTarget); // idempotent
  assert.equal(listeners.get('error').length, 1);
  assert.equal(listeners.get('unhandledrejection').length, 1);

  listeners.get('error')[0]({
    error: new TypeError('bad state'),
    filename: 'http://127.0.0.1:8787/static/js/main.js?secret=1#hash',
    lineno: 42,
    colno: 7,
  });
  listeners.get('unhandledrejection')[0]({ reason: new Error('async boom') });
  const captured = getRecentErrors();
  assert.equal(captured.length, 2);
  assert.equal(captured[0].message, 'Uncaught error');
  assert.equal(captured[0].meta.filename, 'http://127.0.0.1:8787/static/js/main.js');
  assert.equal(captured[1].message, 'Unhandled promise rejection');
  assert.equal(captured[1].error.message, 'async boom');
  uninstall();
  assert.equal(listeners.get('error').length, 0);

  // 3. ensureGlossary and preloadArticleGlossary retry and recover after transient failure
  invalidateGlossary();
  clearRecentErrors();
  let glossaryAttempts = 0;
  let articleAttempts = 0;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/api/glossary')) {
      glossaryAttempts += 1;
      if (glossaryAttempts === 1) {
        return { ok: false, status: 503, text: async () => JSON.stringify({ detail: 'temporary outage' }) };
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          entries: { 'w:casa': [{ lemma: 'casa', gloss: 'house', article: 'demo' }] },
        }),
      };
    }
    if (String(url).includes('/api/glossary/article/demo-article')) {
      articleAttempts += 1;
      if (articleAttempts === 1) {
        throw new Error('network hiccup');
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          entries: { 'w:perro': [{ lemma: 'perro', gloss: 'dog', article: 'demo-article' }] },
        }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const firstGlossary = await ensureGlossary();
  assert.deepEqual(firstGlossary, {});
  assert.equal(glossaryAttempts, 1);

  const secondGlossary = await ensureGlossary();
  assert.equal(glossaryAttempts, 2, 'second ensureGlossary call must retry after transient failure');
  assert.equal(secondGlossary['w:casa'][0].gloss, 'house');
  assert.equal(localEntry('casa', 'demo')?.gloss, 'house');

  // Cached now — third call should not refetch
  await ensureGlossary();
  assert.equal(glossaryAttempts, 2);

  const firstArticle = await preloadArticleGlossary('demo-article');
  assert.deepEqual(firstArticle, {});
  assert.equal(articleAttempts, 1);

  const secondArticle = await preloadArticleGlossary('demo-article');
  assert.equal(articleAttempts, 2, 'second preloadArticleGlossary call must retry after transient failure');
  assert.equal(secondArticle['w:perro'][0].gloss, 'dog');
  assert.equal(localEntry('perro', 'demo-article')?.gloss, 'dog');

  // Cached now — third call should not refetch
  await preloadArticleGlossary('demo-article');
  assert.equal(articleAttempts, 2);

  const apiWarns = getRecentErrors().filter((e) => e.scope === 'api' && e.level === 'warn');
  assert.equal(apiWarns.length, 2, 'both transient glossary failures must be logged via diag.js');
} finally {
  console.warn = origWarn;
  console.error = origError;
}

console.log('wave7c diag and glossary retry checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 7C diag/glossary checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave7c diag and glossary retry checks passed" in proc.stdout


def test_native_node_test_suites() -> None:
    if os.environ.get("CI"):
        pytest.skip("Native Node tests are covered by the CI quality job")
    node = _require_node()
    proc = subprocess.run(
        [node, "--test"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"node --test failed:\n{proc.stdout}\n{proc.stderr}"


def _extract_top_level_css_selectors(css_text: str) -> list[str]:
    """Return every individual top-level selector from a CSS stylesheet."""
    import re

    clean = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
    selectors: list[str] = []
    i = 0
    n = len(clean)
    while i < n:
        while i < n and clean[i].isspace():
            i += 1
        if i >= n:
            break
        j = i
        in_str: str | None = None
        while j < n:
            ch = clean[j]
            if in_str:
                if ch == "\\":
                    j += 2
                    continue
                if ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'"):
                    in_str = ch
                elif ch in ("{", ";"):
                    break
            j += 1
        if j >= n:
            break
        header = re.sub(r"\s+", " ", clean[i:j]).strip()
        if clean[j] == ";":
            i = j + 1
            continue
        depth = 1
        k = j + 1
        in_str = None
        while k < n and depth > 0:
            ch = clean[k]
            if in_str:
                if ch == "\\":
                    k += 2
                    continue
                if ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'"):
                    in_str = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
            k += 1
        if header and not header.startswith("@"):
            cur: list[str] = []
            pdepth = 0
            for ch in header:
                if ch in "([":
                    pdepth += 1
                    cur.append(ch)
                elif ch in ")]":
                    pdepth -= 1
                    cur.append(ch)
                elif ch == "," and pdepth == 0:
                    sel = "".join(cur).strip()
                    if sel:
                        selectors.append(sel)
                    cur = []
                else:
                    cur.append(ch)
            sel = "".join(cur).strip()
            if sel:
                selectors.append(sel)
        i = k
    return selectors


def test_components_css_sync_and_style_css_no_duplicate_top_level_selectors() -> None:
    ui_static = ROOT / "packages" / "ui" / "static"
    src_components = ui_static / "components.css"
    dst_components = EXT_DIR / "vendor" / "components.css"
    assert src_components.is_file(), "packages/ui/static/components.css must exist"
    assert dst_components.is_file(), "packages/extension/vendor/components.css must exist"
    assert src_components.read_bytes() == dst_components.read_bytes(), (
        "vendor/components.css must stay byte-identical to packages/ui/static/components.css"
    )

    sync_source = SYNC_SCRIPT.read_text(encoding="utf-8")
    assert '"components.css"' in sync_source, "SYNC_MAP must include components.css"
    proc = subprocess.run(
        [sys.executable, str(SYNC_SCRIPT), "--check"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"sync --check failed:\n{proc.stdout}\n{proc.stderr}"

    style_css = (ui_static / "style.css").read_text(encoding="utf-8")
    selectors = _extract_top_level_css_selectors(style_css)
    seen: set[str] = set()
    duplicates: list[str] = []
    for sel in selectors:
        if sel in seen:
            duplicates.append(sel)
        seen.add(sel)
    assert not duplicates, f"Duplicate top-level selectors in style.css: {duplicates[:20]}"


def test_wave11b_ruby_mdinline_hanja_and_capture_stripping_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

// 1. mdInline ruby rendering and XSS escaping
{
  const { mdInline } = await importLocal('packages/ui/static/js/lib/markdown.js');
  const enJaPair = {
    id: 'en-ja',
    base: { code: 'en', name: 'English', reading_aids: [] },
    target: {
      code: 'ja',
      name: 'Japanese',
      reading_aids: [{
        id: 'furigana',
        kind: 'ruby',
        label: 'Furigana',
        default_mode: 'adaptive',
        applies_to: 'both',
        modes: ['adaptive', 'all', 'off'],
        aid_script_pattern: '[\\u3040-\\u309f\\u30a0-\\u30ff]',
      }],
    },
  };
  assert.equal(
    mdInline('{食|た}べる and **{経済|けいざい}**', enJaPair),
    '<ruby class="aid-furigana">食<rp>(</rp><rt class="reading-aid">た</rt><rp>)</rp></ruby>べる and <strong><ruby class="aid-furigana">経済<rp>(</rp><rt class="reading-aid">けいざい</rt><rp>)</rp></ruby></strong>',
  );
  const xss = mdInline('{<img src=x onerror=1>|<script>alert(1)</script>}');
  assert.ok(!xss.includes('<script>'));
  assert.ok(!xss.includes('<img'));
  assert.ok(xss.includes('&lt;img src=x onerror=1&gt;'));
  assert.ok(xss.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.ok(xss.includes('<ruby class="aid-ruby">') && xss.includes('<rt class="reading-aid">'));
}

// 2. prose-renderer.js and reader.js wire f.hanja, data-save-hanja, and post hanja to /api/word/save
const readerSrc = fs.readFileSync(path.join(root, 'packages/ui/static/js/views/reader.js'), 'utf8');
const proseRendererSrc = fs.readFileSync(path.join(root, 'packages/ui/static/js/views/reader/prose-renderer.js'), 'utf8');
assert.ok(proseRendererSrc.includes('f.hanja'), 'renderRail must display f.hanja');
assert.ok(proseRendererSrc.includes('data-save-hanja='), 'renderRail must bind data-save-hanja');
assert.ok(
  /import\s*\{[^}]*\bdefaultFocusItemHtml\b[^}]*\}\s*from\s*['"]\.\/reader\/prose-renderer\.js['"]/.test(readerSrc),
  'reader.js must import defaultFocusItemHtml from prose-renderer.js',
);
assert.ok(
  readerSrc.includes('renderFocusItem: defaultFocusItemHtml'),
  'reader.js must pass defaultFocusItemHtml to renderRail',
);
assert.ok(readerSrc.includes('hanja: button.dataset.saveHanja || null'), 'save handler must send hanja');

// 3. capture.js strips <rt> and <rp> from selectionText and fallbackText, with safe fallback
const captureSource = fs.readFileSync(path.join(root, 'packages/extension/capture.js'), 'utf8');
const sandbox = { TextEncoder, URL };
sandbox.globalThis = sandbox;
vm.runInNewContext(captureSource, sandbox);

function makeText(value) {
  return {
    nodeType: 3,
    nodeValue: String(value),
    get textContent() { return this.nodeValue; },
    cloneNode() { return makeText(this.nodeValue); },
  };
}

function makeEl(tag, attrs = {}, children = []) {
  const attrMap = new Map(Object.entries(attrs));
  const el = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    childNodes: [],
    parentNode: null,
    get attributes() {
      return [...attrMap.entries()].map(([name, value]) => ({ name, value }));
    },
    getAttribute(name) {
      const key = [...attrMap.keys()].find((k) => k.toLowerCase() === name.toLowerCase());
      return key !== undefined ? attrMap.get(key) : null;
    },
    setAttribute(name, value) { attrMap.set(name, String(value)); },
    appendChild(child) {
      child.parentNode = this;
      this.childNodes.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx >= 0) this.childNodes.splice(idx, 1);
      child.parentNode = null;
    },
    remove() {
      if (this.parentNode) this.parentNode.removeChild(this);
    },
    cloneNode(deep = false) {
      const copy = makeEl(tag, Object.fromEntries(attrMap.entries()));
      if (deep) {
        for (const c of this.childNodes) copy.appendChild(c.cloneNode(true));
      }
      return copy;
    },
    querySelectorAll(selector) {
      const wanted = new Set(selector.split(',').map((s) => s.trim().toLowerCase()));
      const out = [];
      const walk = (node) => {
        for (const child of node.childNodes || []) {
          if (child.nodeType === 1) {
            if (wanted.has(child.tagName.toLowerCase())) out.push(child);
            walk(child);
          }
        }
      };
      walk(this);
      return out;
    },
    get textContent() {
      return this.childNodes.map((c) => c.textContent || c.nodeValue || '').join('');
    },
    set textContent(v) {
      this.childNodes = v ? [makeText(v)] : [];
    },
    get innerText() { return this.textContent; },
    get outerHTML() {
      const lower = tag.toLowerCase();
      const inner = this.childNodes.map((c) => (c.nodeType === 3 ? c.nodeValue : c.outerHTML)).join('');
      return `<${lower}>${inner}</${lower}>`;
    },
  };
  for (const child of children) {
    el.appendChild(typeof child === 'string' ? makeText(child) : child);
  }
  return el;
}

const rubyWord = () => makeEl('ruby', {}, [
  '日本',
  makeEl('rp', {}, ['(']),
  makeEl('rt', {}, ['にほん']),
  makeEl('rp', {}, [')']),
]);

const selFragment = makeEl('p', {}, [
  rubyWord(),
  'のニュースを毎日読む習慣は語学学習においてとても大切です。',
]);

// Large body (> 3.5MB) to trigger fallbackText path
const hugeBody = makeEl('body', {}, [
  makeEl('p', {}, [rubyWord(), 'のニュースを読む。']),
  makeEl('div', {}, ['A'.repeat(4 * 1024 * 1024)]),
]);
const head = makeEl('head', {}, [makeEl('title', {}, ['Ruby Page'])]);
const rootEl = makeEl('html', {}, [head, hugeBody]);

const doc = {
  title: 'Ruby Page',
  contentType: 'text/html',
  documentElement: rootEl,
  head,
  body: hugeBody,
  createElement: (tag) => makeEl(tag),
  createTextNode: (v) => makeText(v),
  querySelectorAll: () => [],
};
const win = {
  location: { href: 'https://example.com/jp', protocol: 'https:' },
  getComputedStyle: () => ({}),
  getSelection: () => ({
    rangeCount: 1,
    getRangeAt: () => ({ cloneContents: () => selFragment.cloneNode(true) }),
    toString: () => '日本(にほん)のニュースを毎日読む習慣は語学学習においてとても大切です。',
  }),
};

const captured = sandbox.__diglotaCapture(doc, win);
assert.equal(captured.ok, true);
assert.equal(captured.selectionText, '日本のニュースを毎日読む習慣は語学学習においてとても大切です。');
assert.ok(!captured.selectionText.includes('にほん'));
assert.ok(!captured.selectionText.includes('('));
assert.ok(captured.fallbackText.startsWith('日本のニュースを読む。'));
assert.ok(!captured.fallbackText.includes('にほん'));

// Safe fallback when cloneNode / rangeCount is unavailable
const fallbackWin = {
  ...win,
  getSelection: () => ({ toString: () => 'Plain selection without range cloning support.' }),
};
const fallbackRes = sandbox.__diglotaCapture(
  { ...doc, body: { innerText: 'Plain body without cloneNode' } },
  fallbackWin,
);
assert.equal(fallbackRes.ok, true);
assert.equal(fallbackRes.selectionText, 'Plain selection without range cloning support.');

console.log('wave11b node parity checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 11B Node parity tests failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave11b node parity checks passed" in proc.stdout


def test_wave16b_extension_dual_pair_pickers_and_profile_job_labels_in_node() -> None:
    popup_html = (EXT_DIR / "popup.html").read_text(encoding="utf-8")
    assert 'id="clip-pair-select"' not in popup_html
    assert 'id="clip-pair-base"' in popup_html and 'aria-label="Base language"' in popup_html
    assert 'id="clip-pair-swap"' in popup_html and 'aria-label="Swap base and target languages"' in popup_html
    assert 'id="clip-pair-target"' in popup_html and 'aria-label="Target language"' in popup_html

    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const { targetLabelForJob: uiTargetLabelForJob } = await importLocal('packages/ui/static/js/lib/job-status.js');
const { targetLabelForJob: extTargetLabelForJob } = await importLocal('packages/extension/vendor/job-status.js');
const { createPopupController } = await importLocal('packages/extension/popup.js');

const profiles = [
  { code: 'en', name: 'English' },
  { code: 'es', name: 'Spanish' },
  { code: 'fr', name: 'French' },
  { code: 'ja', name: 'Japanese' },
  { code: 'ko', name: 'Korean' },
];
const pairs = [
  { id: 'en-es', label: 'English → Spanish', base: profiles[0], target: profiles[1] },
  { id: 'en-fr', label: 'English → French', base: profiles[0], target: profiles[2] },
  { id: 'ja-ko', label: 'Japanese → Korean', base: profiles[3], target: profiles[4] },
  { id: 'en-ja', label: 'English → Japanese', base: profiles[0], target: profiles[3] },
  { id: 'en-ko', label: 'English → Korean', base: profiles[0], target: profiles[4] },
];

for (const fn of [uiTargetLabelForJob, extTargetLabelForJob]) {
  assert.equal(
    fn({ language_pair: 'fr-ja', targetLabel: '' }, { pairs, activePair: pairs[0], profiles, fallback: 'Spanish' }),
    'Japanese',
  );
  assert.equal(
    fn({ result: { language_pair: 'es-ko' } }, { pairs, activePair: pairs[0], profiles, fallback: 'Spanish' }),
    'Korean',
  );
}

const byId = new Map();
const makeEl = (id = '', extra = {}) => {
  const listeners = new Map();
  const classes = new Set();
  const el = {
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    dataset: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async trigger(type) {
      for (const fn of [...(listeners.get(type) || [])]) await fn({ target: this });
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    contains: () => false,
    scrollIntoView: () => {},
    focus: () => {},
    ...extra,
  };
  if (id) byId.set(id, el);
  return el;
};

for (const id of [
  'status-pill', 'status-text', 'status-sr', 'btn-theme', 'btn-options',
  'btn-offline-options', 'btn-retry', 'btn-open-app-settings', 'btn-open-library',
  'btn-switch-edit', 'btn-submit', 'offline-panel', 'offline-title', 'offline-desc',
  'llm-warning', 'capture-section', 'weave-section', 'jobs-section', 'jobs-list',
  'jobs-error', 'capture-loading', 'capture-error', 'capture-error-text',
  'capture-ready', 'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch',
  'excerpt-box', 'clip-excerpt', 'edit-text-field', 'clip-text', 'weave-controls-host',
  'submit-error', 'mode-chips', 'selection-hint', 'clip-pair-row',
  'clip-pair-base', 'clip-pair-target', 'clip-pair-swap', 'live-polite', 'live-assertive',
]) {
  makeEl(id);
}

const doc = {
  body: makeEl('body'),
  activeElement: null,
  documentElement: { dataset: {} },
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
  querySelectorAll: () => [],
};

let activePair = pairs[3]; // en-ja
let inspectLang = 'ko';
const postedPairs = [];

const statusObj = () => ({
  app: 'diglota',
  mode: 'web',
  weave_ready: true,
  active_pair: activePair.id,
  language: activePair,
  languages: pairs,
  profiles,
});

const ctrl = createPopupController({
  doc,
  win: { matchMedia: () => ({ matches: false }), addEventListener() {} },
  chromeApi: {
    storage: { local: { get: async () => ({}), set: async () => {} } },
    tabs: { query: async () => [{ id: 1, url: 'https://example.com/ko', title: 'KO' }] },
    scripting: {
      executeScript: async () => [{
        result: { ok: true, url: 'https://example.com/ko', title: 'KO', html: '<p>Hi</p>', selectionText: '', fallbackText: '' },
      }],
    },
    runtime: {
      openOptionsPage() {},
      sendMessage: async (msg) => {
        if (msg.action === 'getState') return { ok: true, jobs: [], choice: {} };
        if (msg.action === 'discover') return { ok: true, baseUrl: 'http://127.0.0.1:8787', status: statusObj() };
        if (msg.action === 'pollNow') return { ok: true, jobs: [] };
        return { ok: true };
      },
    },
  },
  createApiClientImpl: () => async (url, init = {}) => {
    if (url === '/api/import/options') {
      return { default_level: 'B1', levels: [{ code: 'B1', name: 'B1', grammar: '', suggested_ratio: 0.35 }], amounts: [], weaves: [] };
    }
    if (url === '/api/import/preview') return { description: 'Preview', ratio: 0.35 };
    if (url === '/api/import/inspect') {
      return { ok: true, title: 'KO', words: 180, paragraphs: 2, lang: inspectLang, plain_text: 'Hi', excerpt: 'Hi' };
    }
    if (url === '/api/import/pair' && init.method === 'POST') {
      postedPairs.push(init.body.active_pair);
      const [b, t] = init.body.active_pair.split('-');
      activePair = {
        id: init.body.active_pair,
        base: profiles.find((p) => p.code === b),
        target: profiles.find((p) => p.code === t),
      };
      return { ok: true };
    }
    if (url === '/api/status') return statusObj();
    throw new Error(`Unexpected ${url}`);
  },
});

ctrl.bind();
await ctrl.boot();

// Mismatch synthesis for ko while en-ja is active -> ko-ja
assert.ok(byId.get('clip-lang-mismatch').innerHTML.includes('data-switch-pair="ko-ja"'));

// Mismatch synthesis for ja while en-ja is active -> ja-en
inspectLang = 'ja';
await ctrl.boot();
assert.ok(byId.get('clip-lang-mismatch').innerHTML.includes('data-switch-pair="ja-en"'));

// Swap en-ja -> ja-en
await byId.get('clip-pair-swap').trigger('click');
assert.equal(postedPairs.at(-1), 'ja-en');
assert.equal(byId.get('clip-pair-base').value, 'ja');
assert.equal(byId.get('clip-pair-target').value, 'en');

// Auto-swap when base equals target (base -> en swaps target -> ja => en-ja)
byId.get('clip-pair-base').value = 'en';
await byId.get('clip-pair-base').trigger('change');
assert.equal(postedPairs.at(-1), 'en-ja');

console.log('wave16b extension dual picker checks passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Wave 16B extension dual picker checks failed:\n{proc.stdout}\n{proc.stderr}"
    assert "wave16b extension dual picker checks passed" in proc.stdout


# -- Python unit tests for tools/sync_extension_assets.py ----------------- #

def _import_sync_module():
    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import sync_extension_assets

    return sync_extension_assets


def _make_ico(entries: list[tuple[int, int, bytes]]) -> bytes:
    """Build a minimal ICO binary with the given (width, height, payload) frames."""
    import struct

    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory = bytearray()
    blobs = bytearray()
    for width, height, payload in entries:
        w_byte = 0 if width == 256 else width
        h_byte = 0 if height == 256 else height
        directory.extend(
            struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(payload), offset)
        )
        blobs.extend(payload)
        offset += len(payload)
    return header + bytes(directory) + bytes(blobs)


def _setup_isolated_sync_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sync_mod = _import_sync_module()
    ui_static = tmp_path / "packages" / "ui" / "static"
    ext_dir = tmp_path / "packages" / "extension"
    vendor_dir = ext_dir / "vendor"
    icons_dir = ext_dir / "icons"
    win_assets = tmp_path / "packages" / "win" / "assets"
    default_pair_js = ui_static / "js" / "lib" / "default-pair.js"

    src_a = ui_static / "tokens.css"
    dst_a = vendor_dir / "tokens.css"
    src_b = ui_static / "js" / "lib" / "dom.js"
    dst_b = vendor_dir / "dom.js"

    src_a.parent.mkdir(parents=True, exist_ok=True)
    src_b.parent.mkdir(parents=True, exist_ok=True)
    win_assets.mkdir(parents=True, exist_ok=True)
    src_a.write_text(":root { color: black; }\n", encoding="utf-8")
    src_b.write_text("export const x = 1;\n", encoding="utf-8")

    png_frames = {
        size: sync_mod.PNG_SIGNATURE + f"frame-{size}".encode("ascii")
        for size in sync_mod.ICON_SIZES
    }
    win_ico = win_assets / "diglota.ico"
    win_ico.write_bytes(_make_ico([(s, s, png_frames[s]) for s in sync_mod.ICON_SIZES]))
    win_mark = win_assets / "diglota-mark.png"

    monkeypatch.setattr(sync_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sync_mod, "UI_STATIC", ui_static)
    monkeypatch.setattr(sync_mod, "EXT_DIR", ext_dir)
    monkeypatch.setattr(sync_mod, "VENDOR_DIR", vendor_dir)
    monkeypatch.setattr(sync_mod, "ICONS_DIR", icons_dir)
    monkeypatch.setattr(sync_mod, "WIN_ICO", win_ico)
    monkeypatch.setattr(sync_mod, "WIN_MARK", win_mark)
    monkeypatch.setattr(sync_mod, "DEFAULT_PAIR_JS", default_pair_js)
    monkeypatch.setattr(sync_mod, "SYNC_MAP", ((src_a, dst_a), (src_b, dst_b)))

    return sync_mod, {
        "src_a": src_a,
        "dst_a": dst_a,
        "src_b": src_b,
        "dst_b": dst_b,
        "win_ico": win_ico,
        "win_mark": win_mark,
        "icons_dir": icons_dir,
        "default_pair_js": default_pair_js,
        "png_frames": png_frames,
    }


def test_extract_ico_pngs_handles_malformed_and_valid_inputs(tmp_path: Path) -> None:
    sync_mod = _import_sync_module()
    import struct

    # Missing file
    assert sync_mod._extract_ico_pngs(tmp_path / "missing.ico") == {}

    # Too short (< 6 bytes)
    short = tmp_path / "short.ico"
    short.write_bytes(b"\x00\x00\x01")
    assert sync_mod._extract_ico_pngs(short) == {}

    # Wrong reserved / type header
    bad_hdr = tmp_path / "bad_hdr.ico"
    bad_hdr.write_bytes(struct.pack("<HHH", 1, 2, 1) + b"\x00" * 16)
    assert sync_mod._extract_ico_pngs(bad_hdr) == {}

    # Truncated directory entry (claims 2 entries, only 16 bytes available)
    trunc = tmp_path / "trunc.ico"
    png16 = sync_mod.PNG_SIGNATURE + b"sixteen"
    trunc.write_bytes(
        struct.pack("<HHH", 0, 1, 2)
        + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(png16), 22)
        + png16
    )
    assert sync_mod._extract_ico_pngs(trunc) == {16: png16}

    # Valid ICO with 16x16 PNG, 256x256 (0x0) PNG, non-square PNG (ignored), and non-PNG (ignored)
    png256 = sync_mod.PNG_SIGNATURE + b"twofiftysix"
    mixed = tmp_path / "mixed.ico"
    mixed.write_bytes(
        _make_ico(
            [
                (16, 16, png16),
                (256, 256, png256),
                (16, 32, sync_mod.PNG_SIGNATURE + b"nonsquare"),
                (32, 32, b"NOT_A_PNG_PAYLOAD"),
            ]
        )
    )
    assert sync_mod._extract_ico_pngs(mixed) == {16: png16, 256: png256}


def test_render_icons_with_pillow_handles_missing_pil_missing_mark_and_rendering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sync_mod = _import_sync_module()
    from types import ModuleType

    # ImportError branch when PIL is unavailable
    monkeypatch.setitem(sys.modules, "PIL", None)
    assert sync_mod._render_icons_with_pillow((16, 32)) == {}

    # Stub PIL so this test exercises rendering deterministically even when Pillow is not installed
    class _FakeImage:
        def __init__(self, size: tuple[int, int]) -> None:
            self.width, self.height = size

        def convert(self, _mode: str) -> _FakeImage:
            return self

        def resize(self, size: tuple[int, int], _resample: object) -> _FakeImage:
            return _FakeImage(size)

        def alpha_composite(self, _other: _FakeImage, _dest: tuple[int, int]) -> None:
            return None

        def save(self, buf, *, format: str, optimize: bool) -> None:
            assert format == "PNG"
            assert optimize is True
            buf.write(sync_mod.PNG_SIGNATURE + f"pil-{self.width}x{self.height}".encode("ascii"))

    class _FakeDraw:
        def rounded_rectangle(self, *_args: object, **_kwargs: object) -> None:
            return None

    fake_pil = ModuleType("PIL")
    fake_image_mod = ModuleType("PIL.Image")
    fake_image_mod.LANCZOS = 1  # type: ignore[attr-defined]
    fake_image_mod.open = lambda _path: _FakeImage((200, 100))  # type: ignore[attr-defined]
    fake_image_mod.new = lambda _mode, size, _color: _FakeImage(size)  # type: ignore[attr-defined]
    fake_draw_mod = ModuleType("PIL.ImageDraw")
    fake_draw_mod.Draw = lambda _canvas: _FakeDraw()  # type: ignore[attr-defined]
    fake_pil.Image = fake_image_mod  # type: ignore[attr-defined]
    fake_pil.ImageDraw = fake_draw_mod  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_image_mod)
    monkeypatch.setitem(sys.modules, "PIL.ImageDraw", fake_draw_mod)

    # Missing WIN_MARK returns {}
    missing_mark = tmp_path / "missing-mark.png"
    monkeypatch.setattr(sync_mod, "WIN_MARK", missing_mark)
    assert sync_mod._render_icons_with_pillow((16, 32)) == {}

    # Present WIN_MARK renders PNG bytes for requested sizes
    mark = tmp_path / "diglota-mark.png"
    mark.write_bytes(sync_mod.PNG_SIGNATURE + b"mark")
    monkeypatch.setattr(sync_mod, "WIN_MARK", mark)
    rendered = sync_mod._render_icons_with_pillow((16, 32))
    assert set(rendered) == {16, 32}
    assert rendered[16].startswith(sync_mod.PNG_SIGNATURE)
    assert rendered[32].startswith(sync_mod.PNG_SIGNATURE)

    # expected_icon_bytes fills missing ICO sizes via Pillow
    monkeypatch.setattr(sync_mod, "WIN_ICO", tmp_path / "no-ico.ico")
    icons = sync_mod.expected_icon_bytes()
    assert set(icons) == set(sync_mod.ICON_SIZES)


def test_sync_assets_and_check_assets_error_branches_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sync_mod, env = _setup_isolated_sync_env(tmp_path, monkeypatch)

    # Initial check reports missing generated file, missing targets, and missing icons
    initial_problems = sync_mod.check_assets()
    assert any(p.startswith("MISSING GENERATED:") for p in initial_problems)
    assert any(p.startswith("MISSING TARGET:") for p in initial_problems)
    assert any(p.startswith("MISSING ICON:") for p in initial_problems)

    # Sync succeeds and makes check_assets clean
    assert sync_mod.sync_assets() == 0
    assert sync_mod.check_assets() == []

    # CRLF line endings in default-pair.js are normalized and do not trigger drift
    env["default_pair_js"].write_bytes(
        env["default_pair_js"].read_bytes().replace(b"\n", b"\r\n")
    )
    assert sync_mod.check_assets() == []

    # Drifted default-pair.js
    env["default_pair_js"].write_text("// drifted\n", encoding="utf-8")
    assert any(p.startswith("DRIFTED GENERATED:") for p in sync_mod.check_assets())
    env["default_pair_js"].write_bytes(sync_mod.expected_default_pair_js())

    # Drifted target file
    env["dst_a"].write_text(":root { color: red; }\n", encoding="utf-8")
    assert any(p.startswith("DRIFTED:") for p in sync_mod.check_assets())
    env["dst_a"].write_bytes(env["src_a"].read_bytes())

    # Invalid PNG icon and drifted PNG icon
    icon16 = env["icons_dir"] / "icon-16.png"
    icon16.write_bytes(b"corrupt")
    assert any(p.startswith("INVALID PNG:") for p in sync_mod.check_assets())

    icon16.write_bytes(sync_mod.PNG_SIGNATURE + b"different")
    assert any(p.startswith("DRIFTED ICON:") for p in sync_mod.check_assets())
    icon16.write_bytes(env["png_frames"][16])

    # Missing source file fails both check_assets and sync_assets
    env["src_b"].unlink()
    assert any(p.startswith("MISSING SOURCE:") for p in sync_mod.check_assets())
    assert sync_mod.sync_assets() == 1
    assert "missing source file" in capsys.readouterr().err
    env["src_b"].write_text("export const x = 1;\n", encoding="utf-8")

    # Missing icon generator with existing icon preserves file (returns 0),
    # while missing icon generator without existing file returns 1.
    monkeypatch.setattr(sync_mod, "expected_icon_bytes", lambda: {})
    assert sync_mod.sync_assets() == 0
    icon16.unlink()
    assert sync_mod.sync_assets() == 1
    assert "cannot generate" in capsys.readouterr().err


def test_sync_extension_assets_main_cli_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sync_mod, env = _setup_isolated_sync_env(tmp_path, monkeypatch)

    # --check fails before sync
    assert sync_mod.main(["--check"]) == 1
    assert "MISSING GENERATED:" in capsys.readouterr().err

    # sync succeeds and prints summary
    assert sync_mod.main([]) == 0
    assert "synced 2 vendor files" in capsys.readouterr().out

    # --check passes after sync
    assert sync_mod.main(["--check"]) == 0
    assert "ok: 2 vendor files" in capsys.readouterr().out

    # sync returns non-zero when a source file is missing
    env["src_a"].unlink()
    assert sync_mod.main([]) == 1
    assert "missing source file" in capsys.readouterr().err








