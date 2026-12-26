from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not available in test environment")
    return node


def test_capture_prunes_hidden_subtrees_and_defers_innertext_in_node() -> None:
    node = _require_node()
    script = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const captureSrc = fs.readFileSync(path.resolve('packages/extension/capture.js'), 'utf8');
let textEncoderCalls = 0;
class CountingTextEncoder {
  encode(str) {
    textEncoderCalls += 1;
    return new TextEncoder().encode(str);
  }
}
const sandbox = {
  URL,
  TextEncoder: CountingTextEncoder,
  console,
  globalThis: null,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(captureSrc, sandbox, { filename: 'capture.js' });

function makeText(value) {
  return { nodeType: 3, nodeValue: String(value) };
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
    style: extras.inlineStyle || {},
    shadowRoot: extras.shadowRoot || null,
    _computedStyle: extras.computedStyle || {},
    _onInnerTextRead: extras.onInnerTextRead || null,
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
    get innerText() {
      if (this._onInnerTextRead) this._onInnerTextRead();
      return this.textContent;
    },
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

// 1. Hidden subtrees are pruned into empty stubs with zero descendant getComputedStyle/createElement calls.
{
  const computedCalls = [];
  let createdCount = 0;
  let innerTextReads = 0;

  const hiddenDescendant1 = makeEl('span', { id: 'desc-1' }, ['HIDDEN_ATTR_SECRET']);
  const hiddenDescendant2 = makeEl('span', { id: 'desc-2' }, ['HIDDEN_ARIA_SECRET']);
  const hiddenDescendant3 = makeEl('span', { id: 'desc-3' }, ['HIDDEN_INLINE_DISPLAY_SECRET']);
  const hiddenDescendant4 = makeEl('span', { id: 'desc-4' }, ['HIDDEN_INLINE_VIS_SECRET']);
  const hiddenDescendant5 = makeEl('span', { id: 'desc-5' }, ['HIDDEN_COMPUTED_SECRET']);

  const hiddenByAttr = makeEl('div', { id: 'h-attr' }, [makeEl('p', {}, [hiddenDescendant1])], { hidden: true });
  const hiddenByAria = makeEl('section', { id: 'h-aria', 'aria-hidden': 'true' }, [hiddenDescendant2]);
  const hiddenByInlineDisplay = makeEl('aside', { id: 'h-inline-display' }, [hiddenDescendant3], {
    inlineStyle: { display: 'none' },
  });
  const hiddenByInlineVis = makeEl('nav', { id: 'h-inline-vis' }, [hiddenDescendant4], {
    inlineStyle: { visibility: 'hidden' },
  });
  const hiddenByComputed = makeEl('div', { id: 'h-computed' }, [hiddenDescendant5], {
    computedStyle: { display: 'none' },
  });

  const body = makeEl('body', {}, [
    hiddenByAttr,
    hiddenByAria,
    hiddenByInlineDisplay,
    hiddenByInlineVis,
    hiddenByComputed,
    makeEl('article', {}, [makeEl('p', {}, ['Visible article paragraph text.'])]),
  ], {
    onInnerTextRead: () => { innerTextReads += 1; },
  });
  const head = makeEl('head', {}, [makeEl('title', {}, ['Pruning Test'])]);
  const rootEl = makeEl('html', {}, [head, body]);

  const doc = {
    title: 'Pruning Test',
    contentType: 'text/html',
    documentElement: rootEl,
    head,
    body,
    createElement: (tag) => {
      createdCount += 1;
      return makeEl(tag);
    },
    createTextNode: (v) => makeText(v),
    querySelectorAll: () => [],
  };
  const win = {
    location: { href: 'https://example.com/prune', protocol: 'https:' },
    getComputedStyle: (el) => {
      computedCalls.push(el.getAttribute('id') || el.tagName.toLowerCase());
      return el._computedStyle || {};
    },
    getSelection: () => ({ toString: () => '' }),
  };

  const res = sandbox.__diglotaCapture(doc, win);
  assert.equal(res.ok, true);
  assert.ok(res.html.includes('<div data-diglota-hidden="1"></div>'));
  assert.ok(res.html.includes('<section data-diglota-hidden="1"></section>'));
  assert.ok(res.html.includes('<aside data-diglota-hidden="1"></aside>'));
  assert.ok(res.html.includes('<nav data-diglota-hidden="1"></nav>'));
  assert.ok(res.html.includes('Visible article paragraph text.'));

  for (const secret of [
    'HIDDEN_ATTR_SECRET',
    'HIDDEN_ARIA_SECRET',
    'HIDDEN_INLINE_DISPLAY_SECRET',
    'HIDDEN_INLINE_VIS_SECRET',
    'HIDDEN_COMPUTED_SECRET',
  ]) {
    assert.ok(!res.html.includes(secret), `Hidden descendant leaked: ${secret}`);
  }

  // Fast-pathed hidden elements and all hidden descendants must never call getComputedStyle.
  for (const forbidden of ['h-attr', 'h-aria', 'h-inline-display', 'h-inline-vis', 'desc-1', 'desc-2', 'desc-3', 'desc-4', 'desc-5']) {
    assert.ok(!computedCalls.includes(forbidden), `getComputedStyle should not be called on ${forbidden}`);
  }
  assert.ok(computedCalls.includes('h-computed'), 'computed-style hidden container itself should be checked');

  // Standard page without external shadow-DOM custom elements must not read doc.body.innerText.
  assert.equal(innerTextReads, 0, 'doc.body.innerText must not be read on standard pages');
  // Streaming HTML serializer allocates zero detached DOM elements.
  assert.equal(createdCount, 0, 'streaming serializer must allocate zero detached DOM elements');
  assert.equal(textEncoderCalls, 0, 'streaming serializer must not call TextEncoder.encode');
}

// 2. Lazy innerText read is cached when multiple custom shadow elements exist outside main.
{
  let innerTextReads = 0;
  const custom1 = makeEl('x-card', {}, [], {
    shadowRoot: { childNodes: [makeEl('p', {}, ['Shadow card one'])] },
  });
  const custom2 = makeEl('x-card', {}, [], {
    shadowRoot: { childNodes: [makeEl('p', {}, ['Shadow card two'])] },
  });
  const body = makeEl('body', {}, [custom1, custom2], {
    onInnerTextRead: () => { innerTextReads += 1; },
  });
  const head = makeEl('head', {}, [makeEl('title', {}, ['Shadow Page'])]);
  const rootEl = makeEl('html', {}, [head, body]);
  const doc = {
    title: 'Shadow Page',
    contentType: 'text/html',
    documentElement: rootEl,
    head,
    body,
    createElement: (tag) => makeEl(tag),
    createTextNode: (v) => makeText(v),
    querySelectorAll: () => [],
  };
  const win = {
    location: { href: 'https://example.com/shadow', protocol: 'https:' },
    getComputedStyle: () => ({}),
    getSelection: () => ({ toString: () => '' }),
  };

  const res = sandbox.__diglotaCapture(doc, win);
  assert.equal(res.ok, true);
  assert.equal(innerTextReads, 1, 'doc.body.innerText should be read once and cached');
  assert.ok(res.html.includes('Shadow card one'));
  assert.ok(res.html.includes('Shadow card two'));
}

// 3. 15,000-element DOM with 40% hidden nodes stays under MAX_HTML_BYTES in a single pass.
{
  const visibleChildren = [];
  for (let i = 0; i < 3000; i += 1) {
    visibleChildren.push(makeEl('p', {}, [makeEl('span', {}, [`Visible sentence ${i}.`])]));
  }
  const hiddenChildren = [];
  for (let i = 0; i < 2000; i += 1) {
    hiddenChildren.push(makeEl('div', {}, [
      makeEl('span', {}, [`Hidden menu item ${i} `.repeat(8)]),
      makeEl('span', {}, [`More hidden payload ${i} `.repeat(8)]),
    ]));
  }
  const hiddenDrawer = makeEl('div', { id: 'mega-drawer' }, hiddenChildren, { inlineStyle: { display: 'none' } });
  const body = makeEl('body', {}, [makeEl('article', {}, visibleChildren), hiddenDrawer]);
  const head = makeEl('head', {}, [makeEl('title', {}, ['Large Page'])]);
  const rootEl = makeEl('html', {}, [head, body]);

  let computedCount = 0;
  let createdCount = 0;
  const doc = {
    title: 'Large Page',
    contentType: 'text/html',
    documentElement: rootEl,
    head,
    body,
    createElement: (tag) => {
      createdCount += 1;
      return makeEl(tag);
    },
    createTextNode: (v) => makeText(v),
    querySelectorAll: () => [],
  };
  const win = {
    location: { href: 'https://example.com/large', protocol: 'https:' },
    getComputedStyle: () => {
      computedCount += 1;
      return {};
    },
    getSelection: () => ({ toString: () => '' }),
  };

  const res = sandbox.__diglotaCapture(doc, win);
  assert.equal(res.ok, true);
  assert.equal(res.truncated, false, 'Pruning hidden subtree must keep large page in a single pass');
  assert.ok(!res.html.includes('Hidden menu item'));
  // Streaming serializer allocates zero detached DOM elements even on 15k-node pages.
  assert.equal(createdCount, 0);
  // getComputedStyle called only on visible elements inside body (article + 3000*2 = 6001), never on hiddenDrawer or its descendants.
  assert.equal(computedCount, 6001);
  assert.equal(textEncoderCalls, 0);
}

// 4. Over-3.8MiB fallback uses textContent (zero innerText reflows) and prefers checkVisibility over getComputedStyle.
{
  let innerTextReads = 0;
  let computedStyleCalls = 0;
  let checkVisibilityCalls = 0;
  const makeVisEl = (tag, attrs = {}, children = [], visible = true) => {
    const el = makeEl(tag, attrs, children, {
      onInnerTextRead: () => { innerTextReads += 1; },
    });
    el.checkVisibility = (opts) => {
      assert.equal(opts?.checkVisibilityCSS, true);
      checkVisibilityCalls += 1;
      return visible;
    };
    return el;
  };
  const smallArticle = makeVisEl('article', {}, [makeVisEl('p', {}, ['Small teaser'])]);
  const bigArticle = makeVisEl('article', {}, [makeVisEl('p', {}, ['Primary article body '.repeat(60)])]);
  const hiddenBox = makeVisEl('div', { id: 'css-hidden' }, ['SECRET_VIS'], false);
  const filler = makeVisEl('div', {}, ['X'.repeat(4 * 1024 * 1024)]);
  const body = makeEl('body', {}, [smallArticle, bigArticle, hiddenBox, filler]);
  const head = makeEl('head', {}, [makeEl('title', {}, ['Oversized'])]);
  const rootEl = makeEl('html', {}, [head, body]);
  const doc = {
    title: 'Oversized',
    contentType: 'text/html',
    documentElement: rootEl,
    head,
    body,
    createElement: () => { throw new Error('createElement must not be called'); },
    createTextNode: () => { throw new Error('createTextNode must not be called'); },
    querySelectorAll: () => [smallArticle, bigArticle],
  };
  const win = {
    location: { href: 'https://example.com/big', protocol: 'https:' },
    getComputedStyle: () => {
      computedStyleCalls += 1;
      return {};
    },
    getSelection: () => ({ toString: () => '' }),
  };

  const res = sandbox.__diglotaCapture(doc, win);
  assert.equal(res.ok, true);
  assert.equal(res.truncated, true);
  assert.ok(res.html.includes('Primary article body'));
  assert.ok(!res.html.includes('Small teaser'));
  assert.ok(!res.html.includes('SECRET_VIS'));
  assert.equal(innerTextReads, 0, 'selectLargestPrimaryContainer must not read innerText');
  assert.equal(computedStyleCalls, 0, 'checkVisibility must avoid getComputedStyle when available');
  assert.ok(checkVisibilityCalls > 0);
  assert.equal(textEncoderCalls, 0);
}

console.log('capture pruning tests passed');
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Capture pruning tests failed:\n{proc.stdout}\n{proc.stderr}"
    assert "capture pruning tests passed" in proc.stdout
