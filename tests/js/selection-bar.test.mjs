import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

function makeEl(id = '', opts = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {
    id,
    hidden: false,
    disabled: false,
    innerHTML: '',
    textContent: '',
    style: {},
    dataset: { ...(opts.dataset || {}) },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (force === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (force ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    },
    async dispatch(type, ev = {}) {
      const arr = [...(listeners.get(type) || [])];
      for (const fn of arr) await fn({ target: this, currentTarget: this, preventDefault() {}, stopPropagation() {}, ...ev });
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    focus() { this._focused = true; },
    contains() { return false; },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    append() {},
    appendChild(child) { return child; },
    remove() {},
    getBoundingClientRect() { return { top: 0, left: 0, right: 100, bottom: 20, width: 100, height: 20 }; },
  };
}

describe('components/selection-bar.js interactive selection, keyboard, scroll, and button flows', () => {
  it('shows selection bar on prose selection, navigates buttons with arrow keys, repositions on scroll, and invokes actions', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevRaf = globalThis.requestAnimationFrame;
    const prevCaf = globalThis.cancelAnimationFrame;
    const prevUtter = globalThis.SpeechSynthesisUtterance;
    globalThis.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };

    const {
      focusSelectionBar,
      hideSelectionBar,
      wireSelectionBar,
    } = await import('../../packages/ui/static/js/components/selection-bar.js');

    const bar = makeEl('selection-bar');
    bar.hidden = true;
    bar.offsetWidth = 220;
    bar.offsetHeight = 36;
    const btnSpeak = makeEl('sel-speak', { dataset: { sel: 'speak' } });
    const btnTranslate = makeEl('sel-translate', { dataset: { sel: 'translate' } });
    const btnExplain = makeEl('sel-explain', { dataset: { sel: 'explain' } });
    const barButtons = [btnSpeak, btnTranslate, btnExplain];
    bar.contains = (el) => el === bar || barButtons.includes(el);
    bar.querySelector = (sel) => (sel === 'button:not([disabled])' ? btnSpeak : null);
    bar.querySelectorAll = (sel) => (sel === 'button:not([disabled])' ? barButtons : []);

    const sentEl = makeEl('sent');
    sentEl.textContent = 'Hola mundo bonito.';
    sentEl.closest = (sel) => (sel === '.sent' ? sentEl : null);
    const anchorNode = { nodeType: 3, parentElement: sentEl, textContent: 'Hola mundo' };
    const prose = makeEl('prose');
    prose.contains = (n) => n === anchorNode || n === sentEl;
    const readerBar = makeEl('reader-bar');
    readerBar.getBoundingClientRect = () => ({ top: 0, bottom: 52, left: 0, right: 900, width: 900, height: 52 });

    const popover = makeEl('popover');
    const popTitle = makeEl('pop-title');
    const popSub = makeEl('pop-sub');
    const popBody = makeEl('pop-body');
    const popActions = makeEl('pop-actions');
    const srLive = makeEl('sr-live');
    const byId = new Map([
      ['#selection-bar', bar],
      ['#prose', prose],
      ['#reader-bar', readerBar],
      ['#popover', popover],
      ['#pop-term', makeEl('pop-term')],
      ['#pop-title', popTitle],
      ['#pop-sub', popSub],
      ['#pop-body', popBody],
      ['#pop-actions', popActions],
      ['#sr-live', srLive],
    ]);

    const body = makeEl('body');
    body.classList.add('is-reading');
    const docListeners = new Map();
    const doc = {
      activeElement: null,
      body,
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: (sel) => (sel === '#selection-bar button' ? barButtons : []),
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener: (ev, fn) => {
        if (!docListeners.has(ev)) docListeners.set(ev, []);
        docListeners.get(ev).push(fn);
      },
      removeEventListener() {},
    };
    const emitDoc = (ev, payload = {}) => {
      for (const fn of (docListeners.get(ev) || [])) fn(payload);
    };

    let rectTop = 200;
    const mockSelection = {
      isCollapsed: false,
      rangeCount: 1,
      anchorNode,
      focusNode: anchorNode,
      toString: () => 'Hola mundo',
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: anchorNode,
        startOffset: 0,
        endOffset: 10,
        getBoundingClientRect: () => ({
          left: 100, right: 240, top: rectTop, bottom: rectTop + 20, width: 140, height: 20,
        }),
      }),
    };

    globalThis.document = doc;
    globalThis.window = {
      scrollX: 0,
      scrollY: 0,
      innerWidth: 1024,
      innerHeight: 768,
      getSelection: () => mockSelection,
      getComputedStyle: () => ({ position: 'static' }),
      speechSynthesis: { getVoices: () => [], cancel() {}, speak() {} },
    };
    const pendingRafs = new Set();
    globalThis.requestAnimationFrame = (fn) => {
      const id = setTimeout(() => {
        pendingRafs.delete(id);
        fn();
      }, 0);
      pendingRafs.add(id);
      return id;
    };
    globalThis.cancelAnimationFrame = (id) => {
      pendingRafs.delete(id);
      clearTimeout(id);
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'text/event-stream' },
      body: {
        getReader() {
          let done = false;
          return {
            async read() {
              if (done) return { done: true, value: undefined };
              done = true;
              const chunk = 'event: delta\ndata: {"text":"Hello world"}\n\nevent: done\ndata: {"translation":"Hello world","explanation":"Greeting"}\n\n';
              return { done: false, value: new TextEncoder().encode(chunk) };
            },
          };
        },
      },
    });

    try {
      wireSelectionBar('demo-slug', { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } });
      assert.equal(focusSelectionBar(), false);

      // Trigger mouseup to show selection bar
      emitDoc('mouseup');
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(bar.hidden, false);

      // Focus selection bar and navigate with ArrowRight / ArrowLeft
      assert.equal(focusSelectionBar(), true);
      doc.activeElement = btnSpeak;
      bar.dispatch('keydown', { key: 'ArrowRight', preventDefault() {} });
      doc.activeElement = btnTranslate;
      bar.dispatch('keydown', { key: 'ArrowLeft', preventDefault() {} });

      // Blur out of bar -> resets interacting flag
      bar.dispatch('focusout', { relatedTarget: null });
      doc.activeElement = null;
      await new Promise((r) => setTimeout(r, 15));

      // Scroll while visible -> repositions, then scroll offscreen -> hides
      emitDoc('scroll');
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(bar.hidden, false);
      rectTop = -50;
      emitDoc('scroll');
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(bar.hidden, true);

      // Show again via pointercancel / pointerup / touchend / keyup / selectionchange
      rectTop = 200;
      emitDoc('pointercancel');
      await new Promise((r) => setTimeout(r, 70));
      assert.equal(bar.hidden, false);

      // Click speak, translate, explain buttons
      btnSpeak.dispatch('mousedown', { preventDefault() {} });
      await btnSpeak.dispatch('click');
      assert.equal(bar.hidden, true);

      emitDoc('mouseup');
      await new Promise((r) => setTimeout(r, 20));
      await btnTranslate.dispatch('click');

      emitDoc('mouseup');
      await new Promise((r) => setTimeout(r, 20));
      await btnExplain.dispatch('click');

      hideSelectionBar();
      await new Promise((r) => setTimeout(r, 20));
    } finally {
      hideSelectionBar();
      for (const id of pendingRafs) clearTimeout(id);
      pendingRafs.clear();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.requestAnimationFrame = prevRaf;
      globalThis.cancelAnimationFrame = prevCaf;
      if (prevUtter === undefined) delete globalThis.SpeechSynthesisUtterance;
      else globalThis.SpeechSynthesisUtterance = prevUtter;
    }
  });
});
