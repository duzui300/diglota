import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import {
  CAPTURE_MODES,
  CAPTURE_SCRIPT_FILE,
  invokeOrStageCaptureMode,
  runCaptureBridge,
} from '../../packages/extension/lib/capture-bridge.js';

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const CAPTURE_JS_PATH = path.join(REPO_ROOT, 'packages/extension/capture.js');
const CAPTURE_SRC = fs.readFileSync(CAPTURE_JS_PATH, 'utf8');

function makeNode(tagName, attrs = {}, children = [], extra = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const node = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    childNodes: [...children],
    hidden: Boolean(extra.hidden),
    style: extra.style || {},
    shadowRoot: extra.shadowRoot || null,
    get attributes() {
      return Array.from(attrMap.entries()).map(([name, value]) => ({ name, value }));
    },
    getAttribute(name) {
      return attrMap.has(name) ? attrMap.get(name) : null;
    },
    setAttribute(name, value) {
      attrMap.set(name, String(value));
    },
    appendChild(child) {
      child.parentNode = this;
      this.childNodes.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx >= 0) this.childNodes.splice(idx, 1);
      return child;
    },
    cloneNode(deep) {
      const clonedChildren = deep
        ? this.childNodes.map((c) => (typeof c.cloneNode === 'function' ? c.cloneNode(true) : { ...c }))
        : [];
      return makeNode(tagName, Object.fromEntries(attrMap), clonedChildren, { ...extra });
    },
    get textContent() {
      return this.childNodes.map((c) => (c.nodeType === 3 ? c.nodeValue : c.textContent)).join('');
    },
    get innerText() {
      return this.textContent;
    },
    ...extra,
  };
  for (const child of node.childNodes) {
    if (child && typeof child === 'object') child.parentNode = node;
  }
  return node;
}

function makeText(text) {
  return { nodeType: 3, nodeValue: text, textContent: text };
}

function runCapture(sandboxOverrides = {}) {
  const sandbox = {
    URL,
    TextEncoder,
    ...sandboxOverrides,
  };
  sandbox.globalThis = sandbox;
  sandbox.self = sandbox;
  return {
    result: vm.runInNewContext(CAPTURE_SRC, sandbox, { filename: CAPTURE_JS_PATH }),
    sandbox,
  };
}

describe('extension/lib/capture-bridge.js invokeOrStageCaptureMode', () => {
  it('invokes loaded __diglotaCapture entry points directly for probe, readSelection, and capture', () => {
    const prevCapture = globalThis.__diglotaCapture;
    const prevMode = globalThis.__diglotaCaptureMode;
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const calls = [];
    const fakeDoc = { id: 'doc' };
    const fakeWin = { id: 'win' };

    globalThis.document = fakeDoc;
    globalThis.window = fakeWin;
    globalThis.__diglotaCapture = {
      probeCurrentPage(doc, win) {
        calls.push(['probe', doc, win]);
        return { ok: true, mode: 'probe' };
      },
      readSelectionText(doc, win) {
        calls.push(['readSelection', doc, win]);
        return 'selected text';
      },
      captureCurrentPage(doc, win) {
        calls.push(['capture', doc, win]);
        return { ok: true, mode: 'capture' };
      },
    };

    try {
      assert.deepEqual(invokeOrStageCaptureMode(CAPTURE_MODES.PROBE), {
        __diglotaBridge: true,
        loaded: true,
        value: { ok: true, mode: 'probe' },
      });
      assert.deepEqual(invokeOrStageCaptureMode(CAPTURE_MODES.READ_SELECTION), {
        __diglotaBridge: true,
        loaded: true,
        value: 'selected text',
      });
      assert.deepEqual(invokeOrStageCaptureMode(CAPTURE_MODES.CAPTURE), {
        __diglotaBridge: true,
        loaded: true,
        value: { ok: true, mode: 'capture' },
      });
      assert.equal(calls.length, 3);
      assert.equal(calls[0][1], fakeDoc);
      assert.equal(calls[0][2], fakeWin);
    } finally {
      if (prevCapture === undefined) delete globalThis.__diglotaCapture;
      else globalThis.__diglotaCapture = prevCapture;
      if (prevMode === undefined) delete globalThis.__diglotaCaptureMode;
      else globalThis.__diglotaCaptureMode = prevMode;
      if (prevDoc === undefined) delete globalThis.document;
      else globalThis.document = prevDoc;
      if (prevWin === undefined) delete globalThis.window;
      else globalThis.window = prevWin;
    }
  });

  it('stages __diglotaCaptureMode when __diglotaCapture is not loaded and runs inject fallback in runCaptureBridge', async () => {
    const prevCapture = globalThis.__diglotaCapture;
    const prevMode = globalThis.__diglotaCaptureMode;
    delete globalThis.__diglotaCapture;
    delete globalThis.__diglotaCaptureMode;

    try {
      const staged = invokeOrStageCaptureMode(CAPTURE_MODES.PROBE);
      assert.deepEqual(staged, { __diglotaBridge: true, loaded: false });
      assert.equal(globalThis.__diglotaCaptureMode, CAPTURE_MODES.PROBE);

      const scriptCalls = [];
      const chromeApi = {
        scripting: {
          async executeScript(req) {
            scriptCalls.push(req);
            if (req.func) {
              return [{ result: req.func(...(req.args || [])) }];
            }
            return [{ result: { ok: true, injected: req.files[0] } }];
          },
        },
      };

      const res = await runCaptureBridge(chromeApi, { tabId: 42 }, CAPTURE_MODES.READ_SELECTION);
      assert.deepEqual(res, { ok: true, injected: CAPTURE_SCRIPT_FILE });
      assert.equal(scriptCalls.length, 2);
      assert.equal(scriptCalls[1].files[0], CAPTURE_SCRIPT_FILE);
    } finally {
      if (prevCapture === undefined) delete globalThis.__diglotaCapture;
      else globalThis.__diglotaCapture = prevCapture;
      if (prevMode === undefined) delete globalThis.__diglotaCaptureMode;
      else globalThis.__diglotaCaptureMode = prevMode;
    }
  });
});

describe('extension/capture.js DOM serialization, selection, shadow DOM, and guards', () => {
  it('stays a classic non-module script and exports helpers via module.exports when no document is present', () => {
    assert.equal(/^\s*(?:import|export)\b/m.test(CAPTURE_SRC), false);
    const mod = { exports: {} };
    const { result } = runCapture({ module: mod });
    assert.equal(typeof result.captureCurrentPage, 'function');
    assert.equal(mod.exports.captureCurrentPage, result.captureCurrentPage);
    assert.equal(result.captureCurrentPage(null, null).code, 'no_document');
    assert.equal(result.readSelectionText(null, null), '');
  });

  it('rejects unsupported protocols and PDF tabs and handles probe/readSelection/capture auto-modes', () => {
    const { result: helpers } = runCapture();

    const chromeWin = { location: { href: 'chrome://extensions', protocol: 'chrome:' } };
    const baseDoc = { title: 'Test', contentType: 'text/html' };
    assert.equal(helpers.probeCurrentPage(baseDoc, chromeWin).code, 'unsupported_page');

    const pdfDoc = { title: 'Doc.pdf', contentType: 'application/pdf' };
    const httpsWin = { location: { href: 'https://example.com/file.pdf', protocol: 'https:' } };
    assert.equal(helpers.captureCurrentPage(pdfDoc, httpsWin).code, 'unsupported_pdf');

    // Auto-run mode: probe
    const probeDoc = {
      title: '  Probe Title  ',
      contentType: 'text/html',
      createElement: (tag) => makeNode(tag),
    };
    const selText = 'This is a long enough selected passage for probe mode.';
    const probeWin = {
      location: { href: 'https://example.com/article', protocol: 'https:' },
      getSelection: () => ({
        rangeCount: 1,
        toString: () => selText,
        getRangeAt: () => ({
          cloneContents: () => makeNode('span', {}, [
            makeText('This is a long enough '),
            makeNode('ruby', {}, [
              makeText('selected'),
              makeNode('rp', {}, [makeText('(')]),
              makeNode('rt', {}, [makeText('furigana')]),
              makeNode('rp', {}, [makeText(')')]),
            ]),
            makeText(' passage for probe mode.'),
          ]),
        }),
      }),
    };
    const { result: probeRes, sandbox: probeSandbox } = runCapture({
      document: probeDoc,
      window: probeWin,
      __diglotaCaptureMode: 'probe',
    });
    assert.equal(probeRes.ok, true);
    assert.equal(probeRes.fullCaptured, false);
    assert.equal(probeRes.title, 'Probe Title');
    assert.equal(probeRes.selectionText, selText);
    assert.equal(probeSandbox.__diglotaCaptureMode, undefined);

    // Auto-run mode: readSelection with throwing getSelection and toString fallback
    const { result: readSelRes } = runCapture({
      document: probeDoc,
      window: {
        location: { href: 'https://example.com', protocol: 'https:' },
        getSelection: () => ({ rangeCount: 0, toString: () => '  Fallback selection  ' }),
      },
      __diglotaCaptureMode: 'readSelection',
    });
    assert.equal(readSelRes, 'Fallback selection');

    const throwingWin = {
      location: { href: 'https://example.com', protocol: 'https:' },
      getSelection() { throw new Error('boom'); },
    };
    assert.equal(helpers.readSelectionText(probeDoc, throwingWin), '');
  });

  it('sanitizes head/body, strips hidden/script/form values/unsafe attrs, flattens shadow DOM + slots, and counts UTF-8', () => {
    const { result: helpers } = runCapture();

    const head = makeNode('head', {}, [
      makeNode('title', {}, [makeText('Cafe & <Tea> \u00e9 \u4e2d \ud83d\ude00 \ud83d')]),
      makeNode('meta', { name: 'description', content: 'Safe "meta" <ok>' }),
      makeNode('meta', { name: 'csrf-token', content: 'secret' }),
      makeNode('meta', { property: 'x-session-id', content: 'secret2' }),
      makeNode('link', { rel: 'canonical', href: 'https://example.com/p' }),
      makeNode('link', { rel: 'stylesheet', href: 'https://example.com/a.css' }),
      makeNode('script', { type: 'application/ld+json; charset=utf-8' }, [makeText('{"@type":"Article"}')]),
      makeNode('script', { type: 'text/javascript' }, [makeText('alert(1)')]),
    ]);

    const slottedContent = makeNode('p', {}, [makeText('Slotted paragraph inside shadow DOM.')]);
    const slotEl = makeNode('slot', {}, [], {
      assignedNodes: () => [slottedContent],
    });
    const brokenSlot = makeNode('slot', {}, [makeText('Fallback slot text')], {
      assignedNodes() { throw new Error('slot error'); },
    });
    const shadowHostInMain = makeNode('div', { class: 'card' }, [], {
      shadowRoot: { childNodes: [slotEl, brokenSlot] },
    });
    const customShadowHost = makeNode('my-widget', {}, [], {
      shadowRoot: { childNodes: [makeNode('span', {}, [makeText('Custom shadow text')])] },
    });

    const hiddenByCheckVis = makeNode('div', {}, [makeText('invisible')], {
      checkVisibility: () => false,
    });
    const hiddenByComputed = makeNode('p', {}, [makeText('computed hidden')], {
      checkVisibility() { throw new Error('unsupported'); },
      _computedHidden: true,
    });

    const mainEl = makeNode('main', {}, [
      shadowHostInMain,
      makeNode('a', {
        href: 'https://example.com/ok',
        onclick: 'evil()',
        'bad attr': 'ignored',
      }, [makeText('Safe link')]),
      makeNode('a', { href: 'javascript:alert(1)' }, [makeText('Bad link')]),
      makeNode('img', {
        src: 'data:image/png;base64,AAA',
        srcset: 'a.png 1x, data:image/png;base64,BBB 2x',
        alt: 'photo',
      }),
      makeNode('img', { src: 'https://example.com/hidden.png' }, [], { hidden: true }),
      makeNode('div', { 'aria-hidden': 'true' }, [makeText('aria hidden')]),
      makeNode('div', {}, [makeText('style hidden')], { style: { display: 'none' } }),
      hiddenByCheckVis,
      hiddenByComputed,
      makeNode('input', { type: 'text', value: 'user-secret', checked: 'checked', name: 'q' }),
      makeNode('textarea', { name: 'bio' }, [makeText('private draft')]),
      makeNode('select', { name: 'opt' }, [makeNode('option', { selected: 'selected' }, [makeText('A')])]),
      makeNode('style', {}, [makeText('body{color:red}')]),
      makeNode('script', { type: 'application/ld+json' }, [makeText('{"ok":true}')]),
      makeNode('script', {}, [makeText('evil()')]),
      makeNode('meta', { name: 'csrf-token', content: 'body-secret' }),
      { nodeType: 8, nodeValue: 'comment ignored' },
    ]);

    const body = makeNode('body', {}, [customShadowHost, mainEl]);
    const htmlEl = makeNode('html', {}, [head, body]);
    const doc = {
      title: 'Sanitized Page',
      contentType: 'text/html',
      documentElement: htmlEl,
      head,
      body,
    };
    const win = {
      location: { href: 'https://example.com/page', protocol: 'https:' },
      getComputedStyle: (el) => ({
        display: el._computedHidden ? 'none' : 'block',
        visibility: 'visible',
      }),
      getSelection: () => null,
    };

    const res = helpers.captureCurrentPage(doc, win);
    assert.equal(res.ok, true);
    assert.equal(res.truncated, false);
    assert.ok(res.html.includes('<!DOCTYPE html>'));
    assert.ok(res.html.includes('Slotted paragraph inside shadow DOM.'));
    assert.ok(res.html.includes('Custom shadow text'));
    assert.ok(res.html.includes('application/ld+json'));
    assert.ok(res.html.includes('rel="canonical"'));
    assert.ok(res.html.includes('data-diglota-hidden="1"'));
    assert.equal(res.html.includes('csrf-token'), false);
    assert.equal(res.html.includes('x-session-id'), false);
    assert.equal(res.html.includes('onclick'), false);
    assert.equal(res.html.includes('javascript:'), false);
    assert.equal(res.html.includes('data:image'), false);
    assert.equal(res.html.includes('user-secret'), false);
    assert.equal(res.html.includes('private draft'), false);
    assert.equal(res.html.includes('alert(1)'), false);
    assert.equal(res.html.includes('body{color:red}'), false);
  });

  it('falls back to largest primary container and then fallbackText when HTML exceeds byte limit', () => {
    const { result: helpers } = runCapture();
    const hugeNoise = makeNode('div', {}, [makeText('X'.repeat(4_100_000))]);
    const smallArticle = makeNode('article', {}, [makeText('Short')]);
    const mainArticle = makeNode('article', {}, [makeNode('p', {}, [makeText('Primary article body text.')])]);
    const head = makeNode('head', {}, [makeNode('title', {}, [makeText('Big Page')])]);
    const body = makeNode('body', {}, [hugeNoise, smallArticle, mainArticle]);
    const htmlEl = makeNode('html', {}, [head, body]);
    const doc = {
      title: 'Big Page',
      contentType: 'text/html',
      documentElement: htmlEl,
      head,
      body,
      querySelectorAll: (sel) => (sel.includes('article') ? [smallArticle, mainArticle] : []),
    };
    const win = { location: { href: 'https://example.com/big', protocol: 'https:' } };

    const primaryRes = helpers.captureCurrentPage(doc, win);
    assert.equal(primaryRes.ok, true);
    assert.equal(primaryRes.truncated, true);
    assert.ok(primaryRes.html.includes('Primary article body text.'));

    // When primary container itself exceeds limit, fall back to fallbackText
    const hugePrimary = makeNode('main', {}, [makeText('Y'.repeat(4_100_000))]);
    const hugeBody = makeNode('body', {}, [hugePrimary]);
    const hugeHtml = makeNode('html', {}, [head, hugeBody]);
    const hugeDoc = {
      title: 'Huge Page',
      contentType: 'text/html',
      documentElement: hugeHtml,
      head,
      body: hugeBody,
      querySelector: () => hugePrimary,
    };
    const fallbackRes = helpers.captureCurrentPage(hugeDoc, win);
    assert.equal(fallbackRes.ok, true);
    assert.equal(fallbackRes.truncated, true);
    assert.equal(fallbackRes.html, '');
    assert.equal(fallbackRes.fallbackText.length, 450000);

    // Missing documentElement returns empty serialization
    const emptySerialized = helpers.serializeDocumentForDiglota({ body: null, documentElement: null }, win);
    assert.deepEqual(
      { html: emptySerialized.html, fallbackText: emptySerialized.fallbackText, truncated: emptySerialized.truncated },
      { html: '', fallbackText: '', truncated: false },
    );

    // Ruby stripping via querySelectorAll (remove + parentNode.removeChild)
    let removedByMethod = false;
    let removedByParent = false;
    helpers.stripRubyAnnotations({
      querySelectorAll: () => [
        { remove() { removedByMethod = true; } },
        { parentNode: { removeChild() { removedByParent = true; } } },
      ],
    });
    assert.equal(removedByMethod, true);
    assert.equal(removedByParent, true);

    // Oversized unparseable URL returns ''
    const badUrlRes = helpers.probeCurrentPage(
      { title: 'T', contentType: 'text/html' },
      { location: { href: `not-a-url-${'a'.repeat(2100)}`, protocol: 'https:' } },
    );
    assert.equal(badUrlRes.url, '');
  });
});
