import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import {
  getAllSupportedPairs,
  getAvailablePairs,
  hydrateLanguage,
} from '../../packages/ui/static/js/lib/language.js';
import {
  findPairById,
  renderPreflightResult,
} from '../../packages/ui/static/js/modals/import-preflight.js';
import { targetLabelForJob } from '../../packages/ui/static/js/lib/job-store.js';
import {
  isZeroStarterPair,
  recommendedStarterPairId,
} from '../../packages/ui/static/js/views/library/starter-presets.js';
import { syncLanguageLabels } from '../../packages/ui/static/js/components/shell.js';

const SEVEN_PROFILES = [
  { code: 'en', name: 'English', native_name: 'English' },
  { code: 'es', name: 'Spanish', native_name: 'Español' },
  { code: 'fr', name: 'French', native_name: 'Français' },
  { code: 'de', name: 'German', native_name: 'Deutsch' },
  { code: 'ja', name: 'Japanese', native_name: '日本語' },
  { code: 'ko', name: 'Korean', native_name: '한국어' },
  { code: 'zh', name: 'Chinese', native_name: '中文' },
];

const BUILTIN_PAIRS = [
  { id: 'en-es', base: SEVEN_PROFILES[0], target: SEVEN_PROFILES[1], sample: 'hola' },
  { id: 'en-fr', base: SEVEN_PROFILES[0], target: SEVEN_PROFILES[2] },
  { id: 'en-de', base: SEVEN_PROFILES[0], target: SEVEN_PROFILES[3] },
  { id: 'en-ja', base: SEVEN_PROFILES[0], target: SEVEN_PROFILES[4] },
  { id: 'en-ko', base: SEVEN_PROFILES[0], target: SEVEN_PROFILES[5] },
  { id: 'en-zh', base: SEVEN_PROFILES[0], target: SEVEN_PROFILES[6] },
  { id: 'ja-ko', base: SEVEN_PROFILES[4], target: SEVEN_PROFILES[5] },
];

function hydrateAllSeven(active = 'en-es') {
  hydrateLanguage({
    active,
    pairs: BUILTIN_PAIRS,
    profiles: SEVEN_PROFILES,
  });
}

describe('getAllSupportedPairs enumeration', () => {
  beforeEach(() => {
    hydrateAllSeven('en-es');
  });

  it('enumerates all 42 directed pairs from 7 language profiles while preserving built-in metadata', () => {
    const all = getAllSupportedPairs();
    assert.equal(all.length, 42);
    assert.equal(getAvailablePairs().length, 7);

    const ids = new Set(all.map((p) => p.id));
    assert.equal(ids.size, 42);
    for (const pairId of ['es-en', 'fr-en', 'de-en', 'ja-en', 'ko-en', 'zh-en', 'ko-ja', 'ja-zh', 'zh-ja', 'ko-zh', 'zh-ko']) {
      assert.ok(ids.has(pairId), `expected composed pair ${pairId}`);
    }
    // No self-pairs
    for (const p of SEVEN_PROFILES) {
      assert.ok(!ids.has(`${p.code}-${p.code}`));
    }
    // Built-in metadata preserved on en-es
    const enEs = all.find((p) => p.id === 'en-es');
    assert.equal(enEs.sample, 'hola');
  });

  it('matches composed pairs in findPairById and targetLabelForJob', () => {
    const koJa = findPairById('KO-JA');
    assert.ok(koJa);
    assert.equal(koJa.id, 'ko-ja');
    assert.equal(koJa.base.name, 'Korean');
    assert.equal(koJa.target.name, 'Japanese');

    assert.equal(targetLabelForJob({ language_pair: 'ko-ja' }), 'Japanese');
    assert.equal(targetLabelForJob({ language_pair: 'es-en' }), 'English');
    assert.equal(targetLabelForJob({ language_pair: 'ja-zh' }), 'Chinese');
  });
});

describe('import preflight composed-pair matching', () => {
  it('offers one-click switch to composed pair when detected language mismatches active base', () => {
    hydrateAllSeven('en-es');
    const prevDoc = globalThis.document;
    const host = {
      hidden: true,
      innerHTML: '',
      querySelector(sel) {
        if (sel === '[data-preflight-switch-pair]') return null;
        return null;
      },
    };
    globalThis.document = {
      querySelector(sel) {
        if (sel === '#import-link-preflight') return host;
        if (sel === '#sr-live') return { textContent: '' };
        return null;
      },
      querySelectorAll() { return []; },
    };
    try {
      renderPreflightResult('link', {
        title: 'El café de la mañana',
        words: 320,
        paragraphs: 4,
        lang: 'es',
      }, { silent: true });
      assert.ok(host.innerHTML.includes('data-preflight-switch-pair="es-en"'));
      assert.ok(host.innerHTML.includes('Spanish → English'));

      hydrateAllSeven('en-ja');
      renderPreflightResult('link', {
        title: '서울의 아침',
        words: 280,
        paragraphs: 3,
        lang: 'ko',
      }, { silent: true });
      assert.ok(host.innerHTML.includes('data-preflight-switch-pair="ko-ja"'));
      assert.ok(host.innerHTML.includes('Korean → Japanese'));
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe('shell #pair-switcher composed pair grouping', () => {
  it('populates #pair-switcher with all 42 pairs grouped by base language', () => {
    hydrateAllSeven('ko-ja');
    const prevDoc = globalThis.document;
    const switcher = {
      innerHTML: '',
      value: '',
      dataset: {},
      attrs: new Map(),
      setAttribute(k, v) { this.attrs.set(k, String(v)); },
    };
    globalThis.document = {
      documentElement: { lang: 'en' },
      getElementById(id) { return id === 'pair-switcher' ? switcher : null; },
      querySelector(sel) {
        if (sel === '#pair-switcher') return switcher;
        return null;
      },
      querySelectorAll() { return []; },
    };
    try {
      syncLanguageLabels();
      const optionMatches = switcher.innerHTML.match(/<option value="[^"]+"/g) || [];
      assert.equal(optionMatches.length, 42);
      assert.ok(switcher.innerHTML.includes('<optgroup label="From Korean">'));
      assert.ok(switcher.innerHTML.includes('<option value="ko-ja">'));
      assert.equal(switcher.value, 'ko-ja');
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe('dynamic starter-pair detection in library/starter-presets.js', () => {
  beforeEach(() => {
    hydrateAllSeven('es-en');
  });

  it('uses status.starter_pairs dynamically instead of hardcoded built-ins', () => {
    const status = {
      starter_pairs: ['en-es', 'es-en', 'ko-ja', 'ja-zh'],
    };
    assert.equal(isZeroStarterPair('es-en', { status }), false);
    assert.equal(isZeroStarterPair('ko-ja', { status }), false);
    assert.equal(isZeroStarterPair('fr-ko', { status }), true);

    // Recommendation for fr-ko prefers a pair sharing target/base that actually has starters
    hydrateAllSeven('fr-ko');
    const rec = recommendedStarterPairId('fr-ko', { status });
    assert.ok(['en-es', 'es-en', 'ko-ja', 'ja-zh'].includes(rec));
  });

  it('also recognizes non-imported starter articles passed in directly', () => {
    const status = { starter_pairs: [] };
    const loadedArticles = [
      { slug: 'es-en-morning-coffee', language_pair: 'es-en', imported: false },
      { slug: 'user-import', language_pair: 'fr-ko', imported: true },
    ];
    assert.equal(isZeroStarterPair('es-en', { status, articles: loadedArticles }), false);
    assert.equal(isZeroStarterPair('fr-ko', { status, articles: loadedArticles }), true);
  });
});

describe('palette.js searchable composed-pair switching', () => {
  it('exposes searchable composed pair actions when query is non-empty and switches on selection', async () => {
    hydrateAllSeven('en-es');
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevLoc = globalThis.location;
    const prevFetch = globalThis.fetch;

    const { openPalette, closePalette, invalidatePaletteCache } = await import(
      '../../packages/ui/static/js/components/palette.js'
    );

    const makeEl = (id = '') => {
      const listeners = new Map();
      const el = {
        id,
        hidden: false,
        value: '',
        innerHTML: '',
        textContent: '',
        dataset: {},
        children: [],
        style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        setAttribute() {},
        getAttribute() { return null; },
        removeAttribute() {},
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        dispatch(type, ev = {}) {
          for (const fn of listeners.get(type) || []) fn(ev);
        },
        focus() {},
        scrollIntoView() {},
        appendChild(c) { this.children.push(c); return c; },
        querySelector(sel) {
          if (sel === '#palette-input') return paletteInput;
          if (sel === '#palette-results') return paletteResults;
          return null;
        },
        querySelectorAll() { return []; },
      };
      return el;
    };

    const paletteInput = makeEl('palette-input');
    const paletteResults = makeEl('palette-results');
    const byId = new Map([
      ['#palette-input', paletteInput],
      ['#palette-results', paletteResults],
      ['#toast-host', makeEl('toast-host')],
      ['#sr-live', makeEl('sr-live')],
    ]);
    const body = makeEl('body');
    body.appendChild = (child) => {
      body.children.push(child);
      if (child.id) byId.set(`#${child.id}`, child);
      return child;
    };

    globalThis.document = {
      body,
      activeElement: null,
      documentElement: { dataset: {}, lang: 'en' },
      createElement() { return makeEl(); },
      querySelector(sel) { return byId.get(sel) || null; },
      querySelectorAll() { return []; },
      getElementById(id) { return byId.get(`#${id}`) || null; },
    };
    globalThis.window = {
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() {},
    };
    globalThis.location = { hash: '#/library' };
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/articles')) {
        return { ok: true, status: 200, json: async () => [] };
      }
      if (String(url).includes('/api/vocab')) {
        return { ok: true, status: 200, json: async () => ({ words: [] }) };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    };

    try {
      invalidatePaletteCache();
      openPalette();
      // Empty query should not flood with 41 direct pair-switch rows
      assert.ok(!paletteResults.innerHTML.includes('Switch to Korean → Japanese'));

      // Typing a composed pair code surfaces it immediately
      paletteInput.value = 'ko-ja';
      paletteInput.dispatch('input', {});
      assert.ok(paletteResults.innerHTML.includes('Switch to Korean → Japanese'));
      assert.ok(paletteResults.innerHTML.includes('ko-ja'));

      // Typing language names also matches
      paletteInput.value = 'Japanese Chinese';
      paletteInput.dispatch('input', {});
      assert.ok(paletteResults.innerHTML.includes('Switch to Japanese → Chinese'));
    } finally {
      closePalette();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.location = prevLoc;
      globalThis.fetch = prevFetch;
    }
  });
});
