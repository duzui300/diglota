import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

function makeEl(id = '', opts = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  const el = {
    id,
    hidden: Boolean(opts.hidden),
    disabled: false,
    innerHTML: '',
    textContent: opts.textContent || '',
    title: '',
    value: opts.value || '',
    offsetWidth: opts.offsetWidth || 0,
    offsetHeight: opts.offsetHeight || 0,
    style: {},
    dataset: { ...(opts.dataset || {}) },
    children: [],
    parentElement: null,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (
        force === undefined
          ? (classes.has(c) ? classes.delete(c) : classes.add(c))
          : (force ? classes.add(c) : classes.delete(c))
      ),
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
      for (const fn of arr) {
        await fn({
          target: this,
          currentTarget: this,
          preventDefault() {},
          stopPropagation() {},
          ...ev,
        });
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    focus() { this._focused = true; },
    contains(node) { return node === this || this.children.includes(node); },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    appendChild(child) {
      if (child.parentElement && child.parentElement.children) {
        const prevIdx = child.parentElement.children.indexOf(child);
        if (prevIdx >= 0) child.parentElement.children.splice(prevIdx, 1);
      }
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    insertBefore(child, ref) {
      if (child.parentElement && child.parentElement.children) {
        const prevIdx = child.parentElement.children.indexOf(child);
        if (prevIdx >= 0) child.parentElement.children.splice(prevIdx, 1);
      }
      child.parentElement = this;
      const idx = this.children.indexOf(ref);
      if (idx >= 0) this.children.splice(idx, 0, child);
      else this.children.push(child);
      return child;
    },
    remove() {},
    getBoundingClientRect() { return { top: 0, left: 0, right: 100, bottom: 20, width: 100, height: 20 }; },
  };
  return el;
}

function makeSseResponse(chunks) {
  return {
    ok: true,
    status: 200,
    headers: { get: () => 'text/event-stream' },
    body: {
      getReader() {
        let idx = 0;
        return {
          async read() {
            if (idx >= chunks.length) return { done: true, value: undefined };
            const chunk = chunks[idx++];
            return { done: false, value: new TextEncoder().encode(chunk) };
          },
        };
      },
    },
  };
}

describe('components/selection-bar.js streamSelectionExplain and interactive handlers', () => {
  it('covers streamSelectionExplain streaming, finish, error fallback, resolveSelectionTranslateTarget, and bar events', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;
    const prevRaf = globalThis.requestAnimationFrame;
    const prevCaf = globalThis.cancelAnimationFrame;
    const prevSetTimeout = globalThis.setTimeout;
    const prevClearTimeout = globalThis.clearTimeout;
    const prevUtter = globalThis.SpeechSynthesisUtterance;
    globalThis.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };

    const scheduledTimers = new Map();
    let nextTimerId = 1;
    globalThis.setTimeout = (fn) => {
      const id = nextTimerId++;
      scheduledTimers.set(id, fn);
      return id;
    };
    globalThis.clearTimeout = (id) => {
      scheduledTimers.delete(id);
    };
    const flushTimers = () => {
      const entries = [...scheduledTimers.entries()];
      scheduledTimers.clear();
      for (const [, fn] of entries) fn();
    };

    const rafCallbacks = new Map();
    let nextRafId = 1;
    globalThis.requestAnimationFrame = (fn) => {
      const id = nextRafId++;
      rafCallbacks.set(id, fn);
      return id;
    };
    globalThis.cancelAnimationFrame = (id) => {
      rafCallbacks.delete(id);
    };
    const flushRafs = () => {
      for (let pass = 0; pass < 4 && rafCallbacks.size > 0; pass += 1) {
        const entries = [...rafCallbacks.entries()];
        rafCallbacks.clear();
        for (const [, fn] of entries) fn();
      }
    };
    const drainAll = () => {
      for (let pass = 0; pass < 5 && (scheduledTimers.size > 0 || rafCallbacks.size > 0); pass += 1) {
        flushTimers();
        flushRafs();
      }
    };

    const {
      focusSelectionBar,
      hideSelectionBar,
      resolveSelectionTranslateTarget,
      streamSelectionExplain,
      streamSelectionTranslate,
      wireSelectionBar,
    } = await import('../../packages/ui/static/js/components/selection-bar.js');

    const pair = {
      id: 'en-es',
      base: { code: 'en', name: 'English' },
      target: { code: 'es', name: 'Spanish' },
    };

    assert.equal(
      resolveSelectionTranslateTarget('hola', [{ role: 'target', text: 'hola mundo' }, { role: 'base', text: 'hi' }], pair),
      'English',
    );
    assert.equal(
      resolveSelectionTranslateTarget('hello', [{ role: 'target', text: 'si' }, { role: 'base', text: 'hello world' }], pair),
      'Spanish',
    );

    const bar = makeEl('selection-bar', { hidden: true, offsetWidth: 220, offsetHeight: 36 });
    const btnSpeak = makeEl('sel-speak', { dataset: { sel: 'speak' } });
    const btnTranslate = makeEl('sel-translate', { dataset: { sel: 'translate' } });
    const btnExplain = makeEl('sel-explain', { dataset: { sel: 'explain' } });
    const barButtons = [btnSpeak, btnTranslate, btnExplain];
    bar.contains = (el) => el === bar || barButtons.includes(el);
    bar.querySelector = (sel) => (sel === 'button:not([disabled])' ? btnSpeak : null);
    bar.querySelectorAll = (sel) => (sel === 'button:not([disabled])' ? barButtons : []);

    const sentEl = makeEl('sent', { textContent: 'Hola mundo bonito.' });
    sentEl.closest = (sel) => (sel === '.sent' ? sentEl : null);
    const anchorNode = { nodeType: 3, parentElement: sentEl, textContent: 'Hola mundo' };
    const prose = makeEl('prose');
    prose.contains = (n) => n === anchorNode || n === sentEl;
    const readerBar = makeEl('reader-bar');
    readerBar.getBoundingClientRect = () => ({ top: 0, bottom: 52, left: 0, right: 900, width: 900, height: 52 });

    const popover = makeEl('popover', { hidden: true });
    const popTerm = makeEl('pop-term');
    const popTitle = makeEl('pop-title');
    const popSub = makeEl('pop-sub');
    const popBody = makeEl('pop-body');
    const popActions = makeEl('pop-actions');
    const popStreamOut = makeEl('pop-stream-out');
    const popTransOut = makeEl('pop-trans-out');
    const popSwapDir = makeEl('pop-swap-dir');
    const livePolite = makeEl('live-polite');
    const liveAssertive = makeEl('live-assertive');
    const byId = new Map([
      ['#selection-bar', bar],
      ['#prose', prose],
      ['#reader-bar', readerBar],
      ['#popover', popover],
      ['#pop-term', popTerm],
      ['#pop-title', popTitle],
      ['#pop-sub', popSub],
      ['#pop-body', popBody],
      ['#pop-actions', popActions],
      ['#pop-stream-out', popStreamOut],
      ['#pop-trans-out', popTransOut],
      ['#pop-swap-dir', popSwapDir],
      ['#live-polite', livePolite],
      ['#live-assertive', liveAssertive],
    ]);

    const body = makeEl('body');
    body.classList.add('is-reading');
    const docListeners = new Map();
    const doc = {
      activeElement: null,
      body,
      documentElement: makeEl('html'),
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: (sel) => (sel === '#selection-bar button' ? barButtons : []),
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener(ev, fn) {
        if (!docListeners.has(ev)) docListeners.set(ev, []);
        docListeners.get(ev).push(fn);
      },
      removeEventListener() {},
    };
    const emitDoc = (ev, payload = {}) => {
      for (const fn of (docListeners.get(ev) || [])) fn(payload);
    };

    let rectTop = 200;
    let selectionCollapsed = false;
    const mockSelection = {
      get isCollapsed() { return selectionCollapsed; },
      rangeCount: 1,
      anchorNode,
      focusNode: anchorNode,
      toString: () => (selectionCollapsed ? '' : 'Hola mundo'),
      getRangeAt: () => ({
        collapsed: selectionCollapsed,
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

    const anchor = { left: 120, right: 220, top: 180, bottom: 200, width: 100, height: 20 };

    try {
      // 1. streamSelectionExplain success with delta + done payload
      globalThis.fetch = async () => makeSseResponse([
        'event: delta\ndata: {"text":"**Hola** is a greeting."}\n\n',
        'event: done\ndata: {"explanation":"**Hola** means hello."}\n\n',
      ]);
      await streamSelectionExplain('Hola', anchor, { slug: 'demo', pair, sentence: 'Hola mundo.' });
      drainAll();
      assert.equal(popSub.textContent, 'grammar');
      assert.ok(popBody.innerHTML.includes('means hello'));
      assert.ok(livePolite.textContent.includes('Grammar explanation ready'));

      // 2. streamSelectionExplain error path
      globalThis.fetch = async () => { throw new Error('LLM unavailable'); };
      await streamSelectionExplain('Hola', anchor, { slug: 'demo', pair });
      drainAll();
      assert.ok(popBody.innerHTML.includes('LLM unavailable'));
      assert.ok(liveAssertive.textContent.includes('Explanation failed: LLM unavailable'));

      // 3. streamSelectionTranslate streaming + error path
      globalThis.fetch = async () => makeSseResponse([
        'event: delta\ndata: {"text":"Hello"}\n\n',
        'event: done\ndata: {"translation":"Hello world"}\n\n',
      ]);
      await streamSelectionTranslate('Hola mundo', 'English', anchor, pair, 'demo');
      drainAll();
      assert.ok(popBody.innerHTML.includes('Hello world'));
      assert.ok(livePolite.textContent.includes('Translation into English ready'));

      globalThis.fetch = async () => { throw new Error('Translate offline'); };
      await streamSelectionTranslate('Hola mundo', 'English', anchor, pair, 'demo');
      assert.ok(popBody.innerHTML.includes('Translate offline'));

      // 4. wireSelectionBar handlers: mouseup, pointerup, touchend, pointercancel, keyup, selectionchange, scroll, focus, keys, buttons
      wireSelectionBar('demo', pair);
      emitDoc('mouseup');
      flushTimers();
      assert.equal(bar.hidden, false);

      // Position below selection when near header
      rectTop = 40;
      emitDoc('scroll');
      flushRafs();
      assert.equal(bar.hidden, false);

      // Hide when scrolled above header
      rectTop = 10;
      emitDoc('scroll');
      flushRafs();
      assert.equal(bar.hidden, true);

      // Show again via pointerup / touchend / keyup / selectionchange
      rectTop = 200;
      emitDoc('pointerup');
      flushTimers();
      assert.equal(bar.hidden, false);

      emitDoc('touchend');
      flushTimers();
      emitDoc('keyup', { shiftKey: true, key: 'ArrowRight' });
      flushTimers();
      emitDoc('selectionchange');
      flushTimers();

      // Bar focusin, arrow keys, pointer interaction & pointercancel, focusout
      const prevBtn = makeEl('prev-focus');
      doc.activeElement = btnSpeak;
      await bar.dispatch('focusin', { relatedTarget: prevBtn });
      await bar.dispatch('keydown', { key: 'ArrowRight' });
      assert.equal(btnTranslate._focused, true);
      doc.activeElement = btnTranslate;
      await bar.dispatch('keydown', { key: 'ArrowLeft' });
      assert.equal(btnSpeak._focused, true);

      // Pointer release while interacting
      emitDoc('mouseup');
      emitDoc('pointerup');
      emitDoc('touchend');
      flushTimers();
      emitDoc('pointercancel');
      flushTimers();

      // focusout collapses bar when selection is collapsed
      selectionCollapsed = true;
      doc.activeElement = body;
      await bar.dispatch('focusout', { relatedTarget: null });
      flushTimers();
      assert.equal(bar.hidden, true);

      // Restore selection and test explain + translate + speak button clicks
      selectionCollapsed = false;
      emitDoc('mouseup');
      flushTimers();
      assert.equal(bar.hidden, false);
      assert.equal(focusSelectionBar(), true);

      await btnSpeak.dispatch('mousedown');
      await btnSpeak.dispatch('click');
      assert.equal(bar.hidden, true);

      emitDoc('mouseup');
      flushTimers();
      globalThis.fetch = async () => makeSseResponse([
        'event: done\ndata: {"explanation":"Explained via click"}\n\n',
      ]);
      await btnExplain.dispatch('click');
      assert.ok(popBody.innerHTML.includes('Explained via click'));

      hideSelectionBar({ restoreFocus: true });
      assert.equal(bar.hidden, true);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
      globalThis.requestAnimationFrame = prevRaf;
      globalThis.cancelAnimationFrame = prevCaf;
      globalThis.setTimeout = prevSetTimeout;
      globalThis.clearTimeout = prevClearTimeout;
      globalThis.SpeechSynthesisUtterance = prevUtter;
    }
  });
});

describe('components/read-player.js compact viewport layout and player controls', () => {
  it('moves controls into options host on compact viewports and restores them before stop button on wide viewports', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const bar = makeEl('read-player', { hidden: false });
    const inner = makeEl('read-player-inner');
    const pop = makeEl('player-voices-popover', { hidden: true });
    const actionsHost = makeEl('player-options-actions', { hidden: true });
    const voicesBtn = makeEl('player-voices-btn');
    const rateBtn = makeEl('player-rate');
    const targetBtn = makeEl('player-target-only');
    const stopBtn = makeEl('player-stop');
    const prevBtn = makeEl('player-prev');
    const nextBtn = makeEl('player-next');
    const toggleBtn = makeEl('player-toggle');
    const posEl = makeEl('player-pos');
    const headerBtn = makeEl('btn-read-aloud');
    const voiceSel = makeEl('player-voice', { value: 'es-ES-voice' });
    const baseVoiceSel = makeEl('player-base-voice', { value: 'en-US-voice' });
    const voiceLabel = makeEl('player-voice-label');
    const baseVoiceLabel = makeEl('player-base-voice-label');
    const voicesNote = makeEl('player-voices-note');

    inner.appendChild(rateBtn);
    inner.appendChild(targetBtn);
    inner.appendChild(stopBtn);
    bar.querySelector = (sel) => (sel === '.read-player-inner' ? inner : null);

    const byId = new Map([
      ['#read-player', bar],
      ['#player-voices-popover', pop],
      ['#player-options-actions', actionsHost],
      ['#player-voices-btn', voicesBtn],
      ['#player-rate', rateBtn],
      ['#player-target-only', targetBtn],
      ['#player-stop', stopBtn],
      ['#player-prev', prevBtn],
      ['#player-next', nextBtn],
      ['#player-toggle', toggleBtn],
      ['#player-pos', posEl],
      ['#btn-read-aloud', headerBtn],
      ['#player-voice', voiceSel],
      ['#player-base-voice', baseVoiceSel],
      ['#player-voice-label', voiceLabel],
      ['#player-base-voice-label', baseVoiceLabel],
      ['#player-voices-note', voicesNote],
    ]);

    const body = makeEl('body');
    body.classList.add('reading-mode-target');
    const docListeners = new Map();
    globalThis.document = {
      activeElement: null,
      body,
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      createElement: (tag) => makeEl(tag),
      addEventListener(ev, fn) {
        if (!docListeners.has(ev)) docListeners.set(ev, []);
        docListeners.get(ev).push(fn);
      },
    };

    let compactMatches = true;
    let mediaChangeListener = null;
    const winListeners = new Map();
    let voicesChangedCb = null;
    globalThis.window = {
      matchMedia: () => ({
        get matches() { return compactMatches; },
        addEventListener(_ev, fn) { mediaChangeListener = fn; },
      }),
      addEventListener(ev, fn) {
        if (!winListeners.has(ev)) winListeners.set(ev, []);
        winListeners.get(ev).push(fn);
      },
      speechSynthesis: {
        getVoices: () => [{ name: 'Elena', lang: 'es-ES', localService: true }],
        cancel() {},
        speak() {},
        addEventListener(ev, fn) {
          if (ev === 'voiceschanged') voicesChangedCb = fn;
        },
      },
    };
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify({ ok: true }),
      json: async () => ({ ok: true }),
    });

    try {
      const readPlayer = await import('../../packages/ui/static/js/components/read-player.js');
      readPlayer.initSpeech();

      // Compact viewport: rateBtn & targetBtn moved into actionsHost
      assert.equal(bar.classList.contains('is-compact'), true);
      assert.equal(voicesBtn.textContent, 'Options');
      assert.equal(pop.getAttribute('aria-label'), 'Read aloud options');
      assert.equal(actionsHost.hidden, false);
      assert.equal(rateBtn.parentElement, actionsHost);
      assert.equal(targetBtn.parentElement, actionsHost);

      // Switch to wide viewport via matchMedia change listener
      compactMatches = false;
      assert.equal(typeof mediaChangeListener, 'function');
      mediaChangeListener();
      assert.equal(bar.classList.contains('is-compact'), false);
      assert.equal(voicesBtn.textContent, 'Voices');
      assert.equal(pop.getAttribute('aria-label'), 'Read aloud voices');
      assert.equal(actionsHost.hidden, true);
      assert.equal(rateBtn.parentElement, inner);
      assert.equal(targetBtn.parentElement, inner);
      assert.ok(inner.children.indexOf(targetBtn) < inner.children.indexOf(stopBtn));

      // Voices popover toggle + outside click + voice select change + voiceschanged
      await voicesBtn.dispatch('click');
      assert.equal(pop.hidden, false);
      await voiceSel.dispatch('change');
      await baseVoiceSel.dispatch('change');
      if (voicesChangedCb) voicesChangedCb();

      for (const fn of (docListeners.get('click') || [])) {
        fn({ target: body });
      }
      assert.equal(pop.hidden, true);

      // Trigger stop/prev/next click handlers
      await prevBtn.dispatch('click');
      await nextBtn.dispatch('click');
      await stopBtn.dispatch('click');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});
