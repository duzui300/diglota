import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { findMatchingPairSwitchItems, scoreMatch } from '../../packages/ui/static/js/components/palette.js';

describe('palette.js bounded pair-switch matching', () => {
  const PROFILES = [
    { code: 'en', name: 'English', native_name: 'English' },
    { code: 'es', name: 'Spanish', native_name: 'Español' },
    { code: 'fr', name: 'French', native_name: 'Français' },
    { code: 'de', name: 'German', native_name: 'Deutsch' },
    { code: 'ja', name: 'Japanese', native_name: '日本語' },
    { code: 'ko', name: 'Korean', native_name: '한국어' },
    { code: 'zh', name: 'Chinese', native_name: '中文' },
    { code: 'it', name: 'Italian', native_name: 'Italiano' },
    { code: 'pt', name: 'Portuguese', native_name: 'Português' },
    { code: 'ru', name: 'Russian', native_name: 'Русский' },
    { code: 'ar', name: 'Arabic', native_name: 'العربية' },
  ];
  const ALL_110_PAIRS = [];
  for (const base of PROFILES) {
    for (const target of PROFILES) {
      if (base.code !== target.code) {
        ALL_110_PAIRS.push({ id: `${base.code}-${target.code}`, base, target });
      }
    }
  }
  const activePair = ALL_110_PAIRS.find((p) => p.id === 'en-es');

  it('returns zero pair-switch items for general non-language queries like settings or review', () => {
    assert.equal(ALL_110_PAIRS.length, 110);
    assert.deepEqual(findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, 'settings'), []);
    assert.deepEqual(findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, 'review'), []);
    assert.deepEqual(findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, 'open library'), []);
  });

  it('returns bounded, relevant pair-switch items for language names, codes, native names, and pair IDs', () => {
    const jaMatches = findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, 'japanese');
    assert.ok(jaMatches.length > 0 && jaMatches.length <= 4);
    assert.equal(jaMatches[0].id, 'act-pair:en-ja');

    const exactPair = findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, 'fr-es');
    assert.equal(exactPair.length, 1);
    assert.equal(exactPair[0].id, 'act-pair:fr-es');

    const nativeMatches = findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, '日本語');
    assert.ok(nativeMatches.length > 0 && nativeMatches.length <= 4);
    assert.equal(nativeMatches[0].id, 'act-pair:en-ja');

    const intentMatches = findMatchingPairSwitchItems(ALL_110_PAIRS, activePair, 'switch french');
    assert.ok(intentMatches.length > 0 && intentMatches.length <= 4);
    assert.equal(intentMatches[0].id, 'act-pair:en-fr');
  });
});

describe('palette.js scoreMatch', () => {
  it('returns 1 for empty or whitespace-only queries', () => {
    assert.equal(scoreMatch('', 'open settings', 'open settings config'), 1);
    assert.equal(scoreMatch('   ', 'open settings', 'open settings config'), 1);
  });

  it('scores prefix matches higher than word-boundary, mid-word, and haystack-only matches', () => {
    const prefix = scoreMatch('set', 'settings', 'settings preferences');
    const boundary = scoreMatch('set', 'open settings', 'open settings preferences');
    const midWord = scoreMatch('tin', 'settings', 'settings preferences');
    const haystackOnly = scoreMatch('ollama', 'open settings', 'open settings ollama local');

    assert.equal(prefix, 120);
    assert.equal(boundary, 95);
    assert.equal(midWord, 70);
    assert.equal(haystackOnly, 45);
    assert.ok(prefix > boundary && boundary > midWord && midWord > haystackOnly);
  });

  it('treats hyphen, slash, underscore, and dashes as word boundaries', () => {
    assert.equal(scoreMatch('aloud', 'read-aloud', 'read-aloud'), 95);
    assert.equal(scoreMatch('pair', 'language_pair', 'language_pair'), 95);
    assert.equal(scoreMatch('es', 'en/es', 'en/es'), 95);
  });

  it('sums scores across multiple whitespace-separated tokens', () => {
    const multi = scoreMatch('open ollama', 'open settings', 'open settings ollama');
    assert.equal(multi, 120 + 45);
  });

  it('falls back to fuzzy subsequence scoring when substring tokens miss', () => {
    const fuzzy = scoreMatch('oset', 'open settings', 'open settings');
    assert.ok(fuzzy > 0);
    assert.ok(fuzzy < 45);
  });

  it('returns 0 when query matches neither substrings nor subsequence', () => {
    assert.equal(scoreMatch('zzzz', 'open settings', 'open settings config'), 0);
    assert.equal(scoreMatch('open zzzz', 'open settings', 'open settings config'), 0);
  });
});

describe('palette.js interactive DOM and state flows', () => {
  function makeMockNode(tag = 'div', id = '') {
    const attrs = new Map();
    const classes = new Set();
    const listeners = new Map();
    const node = {
      tagName: tag.toUpperCase(),
      id,
      hidden: false,
      disabled: false,
      checked: true,
      value: '',
      textContent: '',
      _innerHTML: '',
      dataset: {},
      children: [],
      style: {},
      focused: false,
      scrolled: false,
      classList: {
        add: (...c) => c.forEach((x) => classes.add(x)),
        remove: (...c) => c.forEach((x) => classes.delete(x)),
        toggle(c, force) {
          if (force === undefined) {
            if (classes.has(c)) classes.delete(c);
            else classes.add(c);
          } else if (force) classes.add(c);
          else classes.delete(c);
        },
        contains: (c) => classes.has(c),
      },
      setAttribute(k, v) { attrs.set(k, String(v)); },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      removeAttribute(k) { attrs.delete(k); },
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(fn);
      },
      dispatch(type, event = {}) {
        const fns = listeners.get(type) || [];
        for (const fn of fns) fn(event);
      },
      focus() { this.focused = true; },
      scrollIntoView() { this.scrolled = true; },
      appendChild(child) {
        this.children.push(child);
        return child;
      },
      closest(sel) {
        if (sel === '[data-palette-idx]' && this.dataset.paletteIdx !== undefined) return this;
        return null;
      },
      querySelector(sel) {
        if (sel.startsWith('#')) {
          const targetId = sel.slice(1);
          if (this.id === targetId) return this;
          for (const ch of this.children) {
            const found = ch.querySelector?.(sel);
            if (found) return found;
          }
        }
        return null;
      },
      querySelectorAll(sel) {
        if (sel === '.palette-item') return this._paletteRows || [];
        return [];
      },
      get innerHTML() { return this._innerHTML; },
      set innerHTML(val) {
        this._innerHTML = String(val);
        if (this.id === 'palette-results') {
          const rows = [];
          const regex = /id="(palette-opt-(\d+))"[^>]*data-palette-idx="(\d+)"/g;
          let m;
          while ((m = regex.exec(this._innerHTML)) !== null) {
            const row = makeMockNode('button', m[1]);
            row.dataset.paletteIdx = m[3];
            if (m[0].includes('tabindex="-1"') || this._innerHTML.includes(`id="${m[1]}"`) && this._innerHTML.slice(m.index, m.index + 160).includes('tabindex="-1"')) {
              row.setAttribute('tabindex', '-1');
            }
            rows.push(row);
          }
          this._paletteRows = rows;
        }
      },
    };
    return node;
  }

  it('opens, fetches lessons/words, filters, navigates with keyboard/mouse, runs actions, and toggles shortcuts modal', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;
    const prevNavDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');

    const {
      closePalette,
      invalidatePaletteCache,
      isPaletteOpen,
      openPalette,
      registerPaletteActions,
    } = await import('../../packages/ui/static/js/components/palette.js');
    const { openShortcutsModal } = await import('../../packages/ui/static/js/modals/shortcuts-modal.js');
    const { hydrateLanguage } = await import('../../packages/ui/static/js/lib/language.js');

    const byId = new Map();
    const paletteInput = makeMockNode('input', 'palette-input');
    const paletteResults = makeMockNode('div', 'palette-results');
    const modal = makeMockNode('div', 'modal');
    modal.hidden = true;
    const modalTitle = makeMockNode('h2', 'modal-title');
    const modalBody = makeMockNode('div', 'modal-body');
    const modalClose = makeMockNode('button', 'modal-close');
    const shortcutsToggle = makeMockNode('input', 'shortcuts-enabled-toggle');
    shortcutsToggle.checked = true;
    const shortcutsGrid = makeMockNode('div', 'shortcuts-grid');
    const toastHost = makeMockNode('div', 'toast-host');
    const srLive = makeMockNode('div', 'sr-live');

    for (const el of [
      paletteInput, paletteResults, modal, modalTitle, modalBody, modalClose,
      shortcutsToggle, shortcutsGrid, toastHost, srLive,
    ]) {
      byId.set(`#${el.id}`, el);
    }

    const body = makeMockNode('body', 'body');
    body.appendChild = (child) => {
      body.children.push(child);
      if (child.id) byId.set(`#${child.id}`, child);
      if (child.id === 'palette') {
        child.children.push(paletteInput, paletteResults);
      }
      return child;
    };

    const docListeners = new Map();
    const doc = {
      body,
      activeElement: null,
      documentElement: { dataset: {}, lang: 'en' },
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      dispatch(type, event = {}) {
        for (const fn of docListeners.get(type) || []) fn(event);
      },
      createElement(tag) {
        return makeMockNode(tag);
      },
      querySelector(sel) {
        if (sel === '.modal-card') return modal;
        return byId.get(sel) || null;
      },
      querySelectorAll(sel) {
        if (sel === '.palette-item') return paletteResults._paletteRows || [];
        return [];
      },
      getElementById(id) {
        return byId.get(`#${id}`) || null;
      },
    };

    let fetchFail = false;
    globalThis.document = doc;
    globalThis.window = {
      matchMedia: () => ({ matches: false }),
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() {},
    };
    globalThis.location = { hash: '#/read/demo-article', origin: 'http://127.0.0.1:8787' };
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: { platform: 'MacIntel', userAgent: 'Mac' },
    });
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });
    globalThis.fetch = async (url) => {
      if (fetchFail) throw new Error('network down');
      if (String(url).includes('/api/library')) {
        return jsonResp({
          articles: [
            {
              slug: 'cafe-story',
              title: 'Cafe Story',
              author: 'Ana',
              level: 'B1',
              coverage: { text: { types: 10, token_ratio: 0.72 } },
              stats: { target_ratio: 0.35 },
            },
            {
              slug: 'train-ride',
              title: 'Train Ride',
              level: 'A2',
              stats: { target_ratio: 0.25 },
            },
          ],
        });
      }
      if (String(url).includes('/api/words')) {
        return jsonResp({
          words: [
            { id: 1, term: 'ventana', gloss: 'window', stage: 'learning', lemma: 'ventana' },
          ],
        });
      }
      return jsonResp({ ok: true, active: 'en-ja' });
    };

    try {
      hydrateLanguage({
        active: 'en-es',
        pairs: [
          { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
          { id: 'en-ja', base: { code: 'en', name: 'English' }, target: { code: 'ja', name: 'Japanese' } },
        ],
      });

      const triggered = [];
      registerPaletteActions({
        openImport: () => triggered.push('import'),
        openSettings: () => triggered.push('settings'),
        openCardsWithQuery: (q) => triggered.push(`cards:${q}`),
        openShortcuts: () => triggered.push('shortcuts'),
      });

      invalidatePaletteCache('all');
      assert.equal(isPaletteOpen(), false);
      openPalette();
      assert.equal(isPaletteOpen(), true);
      assert.equal(paletteInput.focused, true);

      // Wait for library & words promises to settle and re-render
      await new Promise((r) => setTimeout(r, 20));
      assert.match(paletteResults.innerHTML, /Cafe Story/);
      assert.match(paletteResults.innerHTML, /72% known/);
      assert.match(paletteResults.innerHTML, /25% Spanish/);
      assert.match(paletteResults.innerHTML, /ventana/);
      assert.match(paletteResults.innerHTML, /Read article aloud/);

      const paletteEl = byId.get('#palette');
      // Options must have tabindex="-1" and getFocusable must exclude them so Tab stays on #palette-input
      const { getFocusable } = await import('../../packages/ui/static/js/lib/focus.js');
      assert.match(paletteResults.innerHTML, /role="option"[^>]*tabindex="-1"/);
      const rows = paletteResults._paletteRows;
      assert.ok(rows.length > 2);
      assert.ok(rows.every((r) => r.getAttribute('tabindex') === '-1'));
      const origPaletteQsa = paletteEl.querySelectorAll;
      paletteEl.querySelectorAll = () => [paletteInput, ...rows];
      assert.deepEqual(getFocusable(paletteEl), [paletteInput]);
      doc.activeElement = paletteInput;
      paletteInput.focused = false;
      let tabPrevented = false;
      paletteEl.contains = (el) => el === paletteInput || rows.includes(el);
      paletteEl.dispatch('keydown', { key: 'Tab', preventDefault() { tabPrevented = true; } });
      assert.equal(tabPrevented, true);
      assert.equal(paletteInput.focused, true);
      assert.equal(rows.some((r) => r.focused), false);
      paletteEl.querySelectorAll = origPaletteQsa;

      // Keyboard navigation: ArrowDown, ArrowUp, End, Home, mousemove, focusin
      paletteEl.dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
      paletteEl.dispatch('keydown', { key: 'ArrowUp', preventDefault() {} });
      let endPrevented = false;
      paletteEl.dispatch('keydown', { key: 'End', preventDefault() { endPrevented = true; } });
      assert.equal(endPrevented, true);
      assert.equal(paletteInput.getAttribute('aria-activedescendant'), rows[rows.length - 1].id);
      let homePrevented = false;
      paletteEl.dispatch('keydown', { key: 'Home', preventDefault() { homePrevented = true; } });
      assert.equal(homePrevented, true);
      assert.equal(paletteInput.getAttribute('aria-activedescendant'), rows[0].id);
      paletteEl.dispatch('mousemove', { target: rows[1] });
      paletteEl.dispatch('focusin', { target: rows[2] });

      // Filter to empty match: Home/End should not preventDefault when no options are shown
      paletteInput.value = 'zzzz-no-match';
      paletteInput.dispatch('input');
      assert.match(paletteResults.innerHTML, /Nothing matches/);
      assert.equal(paletteInput.getAttribute('aria-expanded'), 'false');
      let emptyEndPrevented = false;
      paletteEl.dispatch('keydown', { key: 'End', preventDefault() { emptyEndPrevented = true; } });
      assert.equal(emptyEndPrevented, false);

      // Filter to a word and press Enter
      paletteInput.value = 'ventana';
      paletteInput.dispatch('input');
      assert.equal(paletteInput.getAttribute('aria-expanded'), 'true');
      paletteEl.dispatch('keydown', { key: 'Enter', target: paletteInput, preventDefault() {} });
      assert.equal(isPaletteOpen(), false);
      assert.deepEqual(triggered, ['cards:ventana']);

      // Reopen, click backdrop to close, reopen and press Escape
      openPalette();
      paletteEl.dispatch('click', { target: paletteEl });
      assert.equal(isPaletteOpen(), false);

      openPalette();
      // IME composition guard: Escape, ArrowDown, ArrowUp, Enter during composition are no-ops and do not call preventDefault
      paletteInput.value = 'ventana';
      paletteInput.dispatch('input');
      const initialActiveDescendant = paletteInput.getAttribute('aria-activedescendant');
      const triggeredBeforeIme = triggered.length;
      let imePrevented = false;
      let imeStopped = false;
      const imeFlags = [
        { isComposing: true },
        { keyCode: 229 },
        { which: 229 },
      ];
      for (const flag of imeFlags) {
        for (const key of ['Escape', 'ArrowDown', 'ArrowUp', 'Enter']) {
          paletteEl.dispatch('keydown', {
            key,
            target: paletteInput,
            ...flag,
            preventDefault() { imePrevented = true; },
            stopPropagation() { imeStopped = true; },
          });
        }
      }
      paletteEl.dispatch('keydown', {
        key: 'Process',
        target: paletteInput,
        preventDefault() { imePrevented = true; },
        stopPropagation() { imeStopped = true; },
      });
      // Active compositionstart and Safari post-compositionend Enter
      doc.dispatch('compositionstart');
      for (const key of ['Escape', 'ArrowDown', 'ArrowUp', 'Enter']) {
        paletteEl.dispatch('keydown', {
          key,
          target: paletteInput,
          preventDefault() { imePrevented = true; },
          stopPropagation() { imeStopped = true; },
        });
      }
      doc.dispatch('compositionend');
      paletteEl.dispatch('keydown', {
        key: 'Enter',
        isComposing: false,
        keyCode: 13,
        target: paletteInput,
        preventDefault() { imePrevented = true; },
        stopPropagation() { imeStopped = true; },
      });
      assert.equal(imePrevented, false);
      assert.equal(imeStopped, false);
      assert.equal(isPaletteOpen(), true);
      assert.equal(paletteInput.getAttribute('aria-activedescendant'), initialActiveDescendant);
      assert.equal(triggered.length, triggeredBeforeIme);

      let escStopped = false;
      paletteEl.dispatch('keydown', {
        key: 'Escape',
        preventDefault() {},
        stopPropagation() { escStopped = true; },
      });
      assert.equal(escStopped, true);
      assert.equal(isPaletteOpen(), false);

      // Reopen, filter to import action and click row
      openPalette();
      paletteInput.value = 'weave a lesson';
      paletteInput.dispatch('input');
      paletteEl.dispatch('click', { target: paletteResults._paletteRows[0] });
      assert.ok(triggered.includes('import'));

      // Reopen, filter to keyboard shortcuts action and trigger openShortcuts callback
      openPalette();
      paletteInput.value = 'keyboard shortcuts';
      paletteInput.dispatch('input');
      paletteEl.dispatch('click', { target: paletteResults._paletteRows[0] });
      assert.ok(triggered.includes('shortcuts'));

      // openShortcutsModal renders macOS modifier and toggles shortcutsEnabled pref
      openShortcutsModal();
      assert.match(modalBody.innerHTML, /⌘/);
      shortcutsToggle.checked = false;
      shortcutsToggle.dispatch('change');
      assert.equal(shortcutsGrid.classList.contains('is-muted'), true);

      // Invalidate cache & test API failure path gracefully falls back to empty lists
      invalidatePaletteCache('lessons');
      invalidatePaletteCache('words');
      fetchFail = true;
      openPalette();
      await new Promise((r) => setTimeout(r, 20));
      closePalette();
      assert.equal(isPaletteOpen(), false);

      // Verify act-read-aloud labels and keywords across all 4 reader states
      const { reader } = await import('../../packages/ui/static/js/lib/speech.js');
      const prevState = reader.state;
      try {
        reader.state = 'loading';
        openPalette();
        assert.match(paletteResults.innerHTML, /Cancel loading read aloud/);
        paletteInput.value = 'cancel';
        paletteInput.dispatch('input');
        assert.match(paletteResults.innerHTML, /Cancel loading read aloud/);
        paletteInput.value = 'stop';
        paletteInput.dispatch('input');
        assert.match(paletteResults.innerHTML, /Cancel loading read aloud/);
        closePalette();

        reader.state = 'playing';
        openPalette();
        assert.match(paletteResults.innerHTML, /Pause read aloud/);
        closePalette();

        reader.state = 'paused';
        openPalette();
        assert.match(paletteResults.innerHTML, /Resume read aloud/);
        paletteInput.value = 'resume';
        paletteInput.dispatch('input');
        assert.match(paletteResults.innerHTML, /Resume read aloud/);
        closePalette();

        reader.state = 'idle';
        openPalette();
        assert.match(paletteResults.innerHTML, /Read article aloud/);
        closePalette();
      } finally {
        reader.state = prevState;
      }
    } finally {
      invalidatePaletteCache('all');
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
      if (prevNavDesc) Object.defineProperty(globalThis, 'navigator', prevNavDesc);
      else delete globalThis.navigator;
    }
  });
});
