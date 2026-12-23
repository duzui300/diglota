"""Node ESM regression tests for Wave 7A-3 Web UI focus and scroll performance fixes."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _run_node(script: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    res = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, f"Node test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_popover_dialog_semantics_and_paint_entry_focus_retention() -> None:
    html = (ROOT / "packages/ui/static/index.html").read_text(encoding="utf-8")
    assert 'id="popover"' in html
    assert 'role="dialog"' in html
    assert 'aria-labelledby="pop-term"' in html
    # #popover must remain non-modal.
    popover_line = next(line for line in html.splitlines() if 'id="popover"' in line)
    assert 'role="dialog"' in popover_line
    assert 'aria-labelledby="pop-term"' in popover_line
    assert 'tabindex="-1"' in popover_line
    assert 'aria-modal="true"' not in popover_line

    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const elements = new Map();
function makeEl(id, { tag = 'DIV', parent = null } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    id,
    tagName: tag,
    nodeType: 1,
    hidden: false,
    disabled: false,
    isConnected: true,
    parent,
    children: [],
    style: {},
    dataset: {},
    _textContent: '',
    _innerHTML: '',
    offsetWidth: 320,
    offsetHeight: 200,
    classList: {
      _set: new Set(),
      add(...xs) { xs.forEach((x) => this._set.add(x)); },
      remove(...xs) { xs.forEach((x) => this._set.delete(x)); },
      contains(x) { return this._set.has(x); },
      toggle(x, v) { if (v === undefined) { if (this._set.has(x)) this._set.delete(x); else this._set.add(x); } else if (v) this._set.add(x); else this._set.delete(x); },
    },
    get textContent() { return this._textContent; },
    set textContent(v) { this._textContent = String(v); },
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) {
      this._innerHTML = String(v);
      // Disconnect previous children and simulate focus drop to body if activeElement was inside.
      for (const ch of this.children) {
        ch.isConnected = false;
        if (elements.get(ch.id) === ch) elements.delete(ch.id);
        if (globalThis.document.activeElement === ch) {
          globalThis.document.activeElement = globalThis.document.body;
        }
      }
      this.children = [];
      // Parse buttons with id="..." and optional disabled attribute.
      const re = /<button\b([^>]*)>/gi;
      let m;
      while ((m = re.exec(this._innerHTML))) {
        const rawAttrs = m[1];
        const idMatch = rawAttrs.match(/\bid="([^"]+)"/);
        if (!idMatch) continue;
        const btn = makeEl(idMatch[1], { tag: 'BUTTON', parent: this });
        btn.disabled = /\bdisabled\b/.test(rawAttrs);
        this.children.push(btn);
        elements.set(btn.id, btn);
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) { listeners.set(type, fn); },
    getBoundingClientRect() { return { left: 100, top: 100, bottom: 120, right: 160, width: 60, height: 20 }; },
    closest() { return null; },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parent;
      }
      return false;
    },
    focus() {
      globalThis.document.activeElement = this;
    },
  };
  if (id) elements.set(id, el);
  return el;
}

const bodyEl = makeEl('body', { tag: 'BODY' });
const popover = makeEl('popover', { parent: bodyEl });
const popTerm = makeEl('pop-term', { parent: popover });
const popSub = makeEl('pop-sub', { parent: popover });
const popClose = makeEl('pop-close', { tag: 'BUTTON', parent: popover });
const popBody = makeEl('pop-body', { parent: popover });
const popActions = makeEl('pop-actions', { parent: popover });
const livePolite = makeEl('live-polite', { parent: bodyEl });
const liveAssertive = makeEl('live-assertive', { parent: bodyEl });
const topbar = makeEl('topbar', { parent: bodyEl });

globalThis.window = {
  scrollX: 0,
  scrollY: 0,
  innerWidth: 1280,
  innerHeight: 800,
  addEventListener() {},
  dispatchEvent() {},
};
globalThis.document = {
  body: bodyEl,
  documentElement: { lang: 'en', style: { setProperty() {} } },
  activeElement: bodyEl,
  getElementById: (id) => elements.get(id) || null,
  querySelector: (sel) => {
    if (sel.startsWith('#')) return elements.get(sel.slice(1)) || null;
    if (sel === '.topbar') return topbar;
    return null;
  },
  querySelectorAll: () => [],
};

const { paintEntry } = await importLocal('packages/ui/static/js/components/overlays.js');
const anchor = { getBoundingClientRect: () => ({ left: 120, top: 140, bottom: 160, right: 180, width: 60, height: 20 }) };

// 1. Provisional paint, user focuses #pop-save, full paint upgrades #pop-actions -> focus stays on new #pop-save.
paintEntry({ lemma: 'casa', gloss: 'house' }, { word: 'casa', sentence: 'La casa.', slug: 's1', anchor, savedTerm: new Set(), provisional: true });
const provisionalSave = elements.get('pop-save');
assert.ok(provisionalSave);
provisionalSave.focus();
assert.equal(document.activeElement, provisionalSave);

paintEntry({ lemma: 'casa', gloss: 'house', example: 'Mi casa es grande.', model: 'test' }, { word: 'casa', sentence: 'La casa.', slug: 's1', anchor, savedTerm: new Set(), provisional: false });
const upgradedSave = elements.get('pop-save');
assert.notEqual(upgradedSave, provisionalSave, 'button should be recreated by innerHTML');
assert.equal(document.activeElement, upgradedSave, 'focus must be restored to recreated #pop-save');

// 2. Focus on #pop-say stays on #pop-say across re-paint.
const sayBtn = elements.get('pop-say');
sayBtn.focus();
paintEntry({ lemma: 'casa', gloss: 'house', model: 'test' }, { word: 'casa', sentence: 'La casa.', slug: 's1', anchor, savedTerm: new Set(), provisional: false });
assert.equal(document.activeElement, elements.get('pop-say'));

// 3. If #pop-save becomes disabled (already saved), focus falls back to #popover instead of document.body.
elements.get('pop-save').focus();
paintEntry({ lemma: 'casa', gloss: 'house', model: 'test' }, { word: 'casa', sentence: 'La casa.', slug: 's1', anchor, savedTerm: new Set(['casa']), provisional: false });
assert.equal(elements.get('pop-save').disabled, true);
assert.equal(document.activeElement, popover, 'disabled #pop-save must fall back to #popover');

// 4. Focus on #pop-close remains on #pop-close.
popClose.focus();
paintEntry({ lemma: 'casa', gloss: 'house', model: 'test' }, { word: 'casa', sentence: 'La casa.', slug: 's1', anchor, savedTerm: new Set(), provisional: false });
assert.equal(document.activeElement, popClose);
"""
    _run_node(script)


def test_reader_scroll_raf_coalescing_read_before_write_and_toc_caching() -> None:
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

const windowListeners = new Map();
const ops = [];
let rafSeq = 0;
const rafQueue = new Map();
let resizeObserverInstance = null;

globalThis.requestAnimationFrame = (fn) => {
  const id = ++rafSeq;
  rafQueue.set(id, fn);
  return id;
};
globalThis.cancelAnimationFrame = (id) => {
  rafQueue.delete(id);
};
globalThis.ResizeObserver = class {
  constructor(cb) {
    this.cb = cb;
    this.disconnected = false;
    resizeObserverInstance = this;
  }
  observe(target) { this.target = target; }
  disconnect() { this.disconnected = true; }
  trigger() { if (!this.disconnected) this.cb([]); }
};

let scrollY = 0;
const proseHeight = 2000;
const headingDocTops = new Map([[0, 100], [2, 600], [4, 1200]]);
let headingRectReads = 0;

function makeClassList(onMutate) {
  const set = new Set();
  return {
    add(...xs) { xs.forEach((x) => set.add(x)); if (onMutate) onMutate('classList.add'); },
    remove(...xs) { xs.forEach((x) => set.delete(x)); if (onMutate) onMutate('classList.remove'); },
    contains(x) { return set.has(x); },
    toggle(x, v) {
      const next = v === undefined ? !set.has(x) : Boolean(v);
      if (next) set.add(x); else set.delete(x);
      if (onMutate) onMutate('classList.toggle');
      return next;
    },
  };
}

const tocLinks = [];
const headings = new Map();
const focusedLog = [];

const progressFill = {
  id: 'reader-progress-fill',
  style: new Proxy({}, {
    set(target, prop, val) {
      ops.push(`write:fill.${String(prop)}`);
      target[prop] = val;
      return true;
    },
  }),
};

const progressBar = {
  attrs: new Map(),
  setAttribute(k, v) {
    ops.push(`write:bar.${k}`);
    this.attrs.set(k, String(v));
  },
  getAttribute(k) { return this.attrs.get(k) || null; },
};

const proseEl = {
  id: 'prose',
  offsetTop: 80,
  get offsetHeight() {
    ops.push('read:prose.offsetHeight');
    return proseHeight;
  },
  getBoundingClientRect() {
    ops.push('read:prose.rect');
    return { top: 80 - scrollY, bottom: 80 - scrollY + proseHeight, height: proseHeight };
  },
  addEventListener() {},
  querySelectorAll: () => [],
};

const viewEl = {
  id: 'view',
  className: 'view',
  _innerHTML: '',
  setAttribute() {},
  get innerHTML() { return this._innerHTML; },
  set innerHTML(html) {
    this._innerHTML = String(html);
    tocLinks.length = 0;
    headings.clear();
    // Parse rendered headings #sec-N and verify tabindex="-1".
    const hRe = /<h[23]\s+id="sec-(\d+)"([^>]*)>/g;
    let hm;
    while ((hm = hRe.exec(this._innerHTML))) {
      const idx = Number(hm[1]);
      const attrs = hm[2];
      assert.ok(attrs.includes('tabindex="-1"'), `heading sec-${idx} must have tabindex="-1"`);
      const hNode = {
        id: `sec-${idx}`,
        isConnected: true,
        attrs: new Map([['tabindex', '-1']]),
        hasAttribute(k) { return this.attrs.has(k); },
        setAttribute(k, v) { this.attrs.set(k, String(v)); },
        getBoundingClientRect() {
          headingRectReads += 1;
          ops.push(`read:sec-${idx}.rect`);
          const docTop = headingDocTops.get(idx) ?? 0;
          return { top: docTop - scrollY };
        },
        scrollIntoView() { ops.push(`scrollIntoView:sec-${idx}`); },
        focus(opts) { focusedLog.push({ id: this.id, opts }); },
      };
      headings.set(hNode.id, hNode);
    }
    const linkRe = /data-goto="(\d+)"/g;
    let lm;
    while ((lm = linkRe.exec(this._innerHTML))) {
      const idx = lm[1];
      const listeners = new Map();
      tocLinks.push({
        dataset: { goto: idx },
        classList: makeClassList((op) => ops.push(`write:toc-${idx}.${op}`)),
        addEventListener(type, fn) { listeners.set(type, fn); },
        click() {
          const fn = listeners.get('click');
          if (fn) fn({ preventDefault() {} });
        },
      });
    }
  },
  querySelector: () => null,
  querySelectorAll: () => [],
};

const readerBar = { id: 'reader-bar', hidden: true };
const btnDone = { id: 'btn-done', addEventListener() {} };
const btnShare = { id: 'btn-share', addEventListener() {} };
const livePolite = { id: 'live-polite', textContent: '' };

globalThis.window = {
  get scrollY() { return scrollY; },
  scrollX: 0,
  innerWidth: 1280,
  innerHeight: 800,
  localStorage: { getItem: () => null, setItem() {} },
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, new Set());
    windowListeners.get(type).add(fn);
  },
  removeEventListener(type, fn) {
    windowListeners.get(type)?.delete(fn);
  },
  dispatchEvent(ev) {
    for (const fn of [...(windowListeners.get(ev.type) || [])]) fn(ev);
  },
  scrollTo() {},
  getSelection: () => null,
};

globalThis.document = {
  body: { classList: makeClassList() },
  documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
  getElementById(id) {
    if (headings.has(id)) return headings.get(id);
    if (id === 'view') return viewEl;
    if (id === 'prose') return proseEl;
    if (id === 'reader-bar') return readerBar;
    if (id === 'reader-progress-fill') return progressFill;
    if (id === 'btn-done') return btnDone;
    if (id === 'btn-share') return btnShare;
    if (id === 'live-polite') return livePolite;
    return null;
  },
  querySelector(sel) {
    if (sel.startsWith('#')) return this.getElementById(sel.slice(1));
    if (sel === '.reader-progress') return progressBar;
    return null;
  },
  querySelectorAll(sel) {
    if (sel === '#toc .toc-link') return tocLinks;
    return [];
  },
  addEventListener() {},
};

const articlePayload = {
  slug: 'long-article',
  title: 'Long Article',
  stats: { words: 500, target_ratio: 0.3 },
  known: [],
  known_stages: {},
  blocks: [
    { kind: 'h', level: 2, spans: [{ lang: 'en', text: 'Part One' }] },
    { kind: 'p', spans: [{ lang: 'en', text: 'Paragraph one.' }] },
    { kind: 'h', level: 2, spans: [{ lang: 'en', text: 'Part Two' }] },
    { kind: 'p', spans: [{ lang: 'en', text: 'Paragraph two.' }] },
    { kind: 'h', level: 2, spans: [{ lang: 'en', text: 'Part Three' }] },
    { kind: 'p', spans: [{ lang: 'en', text: 'Paragraph three.' }] },
  ],
};

globalThis.fetch = async (url) => {
  if (String(url).includes('/api/article/long-article')) {
    return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => articlePayload, text: async () => JSON.stringify(articlePayload) };
  }
  return { ok: true, status: 200, headers: new Headers({ 'content-type': 'application/json' }), json: async () => ({ entries: {} }), text: async () => '{}' };
};

const { viewReader, currentReaderProgress } = await importLocal('packages/ui/static/js/views/reader.js');
const { runRouteCleanups } = await importLocal('packages/ui/static/js/lib/state.js');

await viewReader('long-article');

// Initial TOC render read offsets once (3 headings) and highlighted Part One (top 100 <= 120).
assert.equal(headingRectReads, 3, 'initial wireToc should read each heading rect once');
assert.equal(tocLinks[0].classList.contains('current'), true);
assert.equal(tocLinks[1].classList.contains('current'), false);

// Clicking a TOC link focuses target heading with preventScroll: true.
tocLinks[1].click();
assert.equal(focusedLog.length, 1);
assert.equal(focusedLog[0].id, 'sec-2');
assert.deepEqual(focusedLog[0].opts, { preventScroll: true });

// 10 rapid scroll events coalesce into 1 rAF callback with strict read-before-write and 0 heading rect re-reads.
ops.length = 0;
headingRectReads = 0;
scrollY = 550; // scrollY + 120 = 670 -> Part Two (600) is active
for (let i = 0; i < 10; i += 1) {
  window.dispatchEvent({ type: 'scroll' });
}
assert.equal(rafQueue.size, 1, '10 scroll events must schedule only 1 rAF');

const [frameId, frameCb] = [...rafQueue.entries()][0];
rafQueue.delete(frameId);
frameCb();

assert.equal(headingRectReads, 0, 'clean scroll frame must reuse cached heading offsets');
assert.equal(tocLinks[0].classList.contains('current'), false);
assert.equal(tocLinks[1].classList.contains('current'), true);

// Verify strict read-before-write ordering in ops.
const firstWriteIdx = ops.findIndex((o) => o.startsWith('write:'));
const lastReadIdx = ops.map((o) => o.startsWith('read:')).lastIndexOf(true);
assert.ok(firstWriteIdx >= 0 && lastReadIdx >= 0);
assert.ok(lastReadIdx < firstWriteIdx, `reads must precede writes, got: ${JSON.stringify(ops)}`);

// ResizeObserver invalidates cached heading offsets, so next scroll frame refreshes them.
headingDocTops.set(2, 900);
resizeObserverInstance.trigger();
scrollY = 560; // scrollY + 120 = 680 < 900 -> back to Part One (100)
window.dispatchEvent({ type: 'scroll' });
const [f2, cb2] = [...rafQueue.entries()][0];
rafQueue.delete(f2);
cb2();
assert.equal(headingRectReads, 3, 'dirty offsets must refresh once after ResizeObserver');
assert.equal(tocLinks[0].classList.contains('current'), true);
assert.equal(tocLinks[1].classList.contains('current'), false);

// Standalone currentReaderProgress still works outside scroll handler.
const prog = currentReaderProgress('long-article');
assert.ok(prog && typeof prog.position === 'number' && prog.position > 0);

// Route cleanup cancels pending scroll frame and disconnects ResizeObserver.
window.dispatchEvent({ type: 'scroll' });
assert.equal(rafQueue.size, 1);
runRouteCleanups();
assert.equal(rafQueue.size, 0, 'route cleanup must cancel pending scroll rAF');
assert.equal(resizeObserverInstance.disconnected, true, 'route cleanup must disconnect ResizeObserver');
"""
    _run_node(script)


def test_library_background_refresh_and_delete_focus_restoration() -> None:
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.cwd();
const importLocal = (rel) => import(pathToFileURL(path.join(root, rel)).href);

let libraryResponse = {
  words: 5,
  articles: [
    { slug: 'a1', title: 'Alpha', shelf: 'Starter', stats: { words: 100, target_ratio: 0.2 }, imported: true, progress: {} },
    { slug: 'a2', title: 'Beta', shelf: 'Starter', stats: { words: 120, target_ratio: 0.2 }, imported: true, progress: {} },
    { slug: 'a3', title: 'Gamma', shelf: 'Starter', stats: { words: 140, target_ratio: 0.2 }, imported: true, progress: {} },
  ],
};

let innerHtmlSets = [];
const byId = new Map();
let cards = [];
let emptyHeading = null;
let searchEl = null;

function makeNode(tag, { id = '', parent = null, dataset = {}, classes = [] } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const node = {
    tagName: tag,
    nodeType: 1,
    id,
    parent,
    dataset,
    hidden: false,
    disabled: false,
    isConnected: true,
    style: {},
    value: '',
    selectionStart: 0,
    selectionEnd: 0,
    classList: {
      _set: new Set(classes),
      add(...xs) { xs.forEach((x) => this._set.add(x)); },
      remove(...xs) { xs.forEach((x) => this._set.delete(x)); },
      contains(x) { return this._set.has(x); },
      toggle(x, v) { if (v) this._set.add(x); else this._set.delete(x); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) { listeners.set(type, fn); },
    async triggerClick() {
      const fn = listeners.get('click');
      if (fn) await fn({ stopPropagation() {}, preventDefault() {} });
    },
    setSelectionRange(s, e) {
      this.selectionStart = s;
      this.selectionEnd = e;
    },
    focus() {
      globalThis.document.activeElement = this;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel === '.card[data-slug]' && cur.classList.contains('card') && cur.dataset.slug) return cur;
        cur = cur.parent;
      }
      return null;
    },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parent;
      }
      return false;
    },
    querySelector(sel) {
      if (sel === '.card-open') return this._openLink || null;
      if (sel === '[data-remove-lesson]') return this._removeBtn || null;
      return null;
    },
  };
  if (id) byId.set(id, node);
  return node;
}

const bodyEl = makeNode('BODY', { id: 'body' });
bodyEl.appendChild = () => {};
const readerBar = makeNode('DIV', { id: 'reader-bar', parent: bodyEl });
const livePolite = makeNode('DIV', { id: 'live-polite', parent: bodyEl });
const toasts = makeNode('DIV', { id: 'toasts', parent: bodyEl });
toasts.appendChild = () => {};
toasts.append = () => {};
const viewEl = makeNode('MAIN', { id: 'view', parent: bodyEl });

Object.defineProperty(viewEl, 'innerHTML', {
  get() { return this._html || ''; },
  set(html) {
    this._html = String(html);
    innerHtmlSets.push(this._html);
    byId.delete('library-search');
    cards = [];
    emptyHeading = null;
    searchEl = null;

    if (this._html.includes('id="library-search"')) {
      const valMatch = this._html.match(/id="library-search"[\s\S]*?value="([^"]*)"/);
      searchEl = makeNode('INPUT', { id: 'library-search', parent: viewEl });
      searchEl.value = valMatch ? valMatch[1] : '';
    }
    const cardRe = /<article class="card" data-slug="([^"]+)"/g;
    let m;
    while ((m = cardRe.exec(this._html))) {
      const slug = m[1];
      const card = makeNode('ARTICLE', { parent: viewEl, dataset: { slug }, classes: ['card'] });
      card._openLink = makeNode('A', { parent: card, classes: ['card-open'] });
      card._removeBtn = makeNode('BUTTON', { parent: card, dataset: { removeLesson: slug } });
      cards.push(card);
    }
    if (this._html.includes('empty-library')) {
      emptyHeading = makeNode('H1', { parent: viewEl });
    }
  },
});

viewEl.querySelector = (sel) => {
  if (sel === '#library-search') return searchEl;
  if (sel === '.empty h1, .empty h2') return emptyHeading;
  return null;
};
viewEl.querySelectorAll = (sel) => {
  if (sel === '.card[data-slug]') return cards;
  if (sel === '[data-remove-lesson]') return cards.map((c) => c._removeBtn);
  return [];
};

globalThis.location = { hash: '#/library' };
globalThis.window = {
  localStorage: { getItem: () => null, setItem() {} },
  addEventListener() {},
  dispatchEvent() {},
};
globalThis.document = {
  body: bodyEl,
  activeElement: bodyEl,
  documentElement: { lang: 'en', dataset: {} },
  createElement: (tag) => {
    const n = makeNode(String(tag).toUpperCase());
    n.remove = () => {};
    return n;
  },
  getElementById: (id) => byId.get(id) || null,
  querySelector(sel) {
    if (sel.startsWith('#')) return byId.get(sel.slice(1)) || null;
    return null;
  },
  querySelectorAll: () => [],
};

globalThis.fetch = async (url, init = {}) => {
  if (String(url).includes('/api/article/') && init.method === 'DELETE') {
    const slug = decodeURIComponent(String(url).split('/api/article/')[1]);
    libraryResponse = {
      ...libraryResponse,
      articles: libraryResponse.articles.filter((a) => a.slug !== slug),
    };
    return {
      ok: true,
      status: 200,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({ words_kept: 5 }),
      text: async () => '{"words_kept":5}',
    };
  }
  return {
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => libraryResponse,
    text: async () => JSON.stringify(libraryResponse),
  };
};

const { viewLibrary } = await importLocal('packages/ui/static/js/views/library.js');

// Initial load
await viewLibrary();
assert.equal(cards.length, 3);

// 1. Background refresh does NOT write a loading spinner and preserves #library-search focus + caret.
searchEl.focus();
searchEl.value = 'be';
searchEl.setSelectionRange(1, 2);
innerHtmlSets = [];
await viewLibrary({ backgroundRefresh: true });
assert.equal(innerHtmlSets.length, 1, 'backgroundRefresh must not paint a loading spinner first');
assert.ok(!innerHtmlSets[0].includes('Loading library'), 'must not render loading spinner');
assert.equal(document.activeElement, searchEl, 'focus must stay on #library-search');
assert.equal(searchEl.selectionStart, 1);
assert.equal(searchEl.selectionEnd, 2);

// 2. Deleting middle card (a2) moves focus to next sibling card's .card-open (a3).
const a2Remove = cards[1]._removeBtn;
await a2Remove.triggerClick(); // arm
await a2Remove.triggerClick(); // confirm delete
assert.equal(cards.length, 2);
assert.equal(document.activeElement, cards[1]._openLink, 'deleting a2 must focus next card a3 .card-open');

// 3. Deleting last card (a3) moves focus to previous sibling card's .card-open (a1).
const a3Remove = cards[1]._removeBtn;
await a3Remove.triggerClick(); // arm
await a3Remove.triggerClick(); // confirm delete
assert.equal(cards.length, 1);
assert.equal(document.activeElement, cards[0]._openLink, 'deleting last card a3 must focus previous card a1 .card-open');

// 4. Deleting final remaining card (a1) moves focus to empty-state heading.
const a1Remove = cards[0]._removeBtn;
await a1Remove.triggerClick(); // arm
await a1Remove.triggerClick(); // confirm delete
assert.equal(cards.length, 0);
assert.equal(document.activeElement, emptyHeading, 'deleting final card must focus empty-state heading');
assert.equal(emptyHeading.getAttribute('tabindex'), '-1');
process.exit(0);
"""
    _run_node(script)
