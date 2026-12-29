import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  bindPairSwitcher,
  collectLanguageProfiles,
  renderProfileOptionsHtml,
  syncProfileSelectElements,
} from '../../packages/ui/static/js/components/pair-switcher.js';
import { syncLanguageLabels } from '../../packages/ui/static/js/components/shell.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');
const IMPORT_SPECIFIER_RE = /(?:^|[\n;])\s*(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]/gm;

function makeControl(tag = 'select', opts = {}) {
  const attrs = new Map();
  const listeners = new Map();
  let innerHtmlWrites = 0;
  let innerHtmlValue = '';
  const el = {
    tagName: tag.toUpperCase(),
    id: opts.id || '',
    value: opts.value ?? '',
    disabled: false,
    dataset: { ...(opts.dataset || {}) },
    get innerHTML() {
      return innerHtmlValue;
    },
    set innerHTML(val) {
      innerHtmlWrites += 1;
      innerHtmlValue = String(val);
    },
    get innerHtmlWrites() {
      return innerHtmlWrites;
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, ev = {}) {
      for (const fn of listeners.get(type) || []) fn({ target: el, ...ev });
    },
  };
  return el;
}

describe('components/pair-switcher.js', () => {
  it('remains a leaf component importing only from ../lib/ modules', () => {
    const src = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/components/pair-switcher.js'),
      'utf8',
    );
    const imports = [...src.matchAll(IMPORT_SPECIFIER_RE)].map((m) => m[1]).sort();
    assert.ok(imports.length > 0);
    for (const spec of imports) {
      assert.ok(spec.startsWith('../lib/'), `Expected leaf lib import, found: ${spec}`);
    }
  });

  it('collectLanguageProfiles deduplicates across availableProfiles, availablePairs, supportedPairs, and activePair', () => {
    const profiles = collectLanguageProfiles({
      availableProfiles: [
        { code: 'en', name: 'English Old' },
        { code: 'en', name: 'English' },
        { code: 'es', name: 'Spanish' },
      ],
      availablePairs: [
        { id: 'en-fr', base: { code: 'en', name: 'EN Pair' }, target: { code: 'fr', name: 'French' } },
      ],
      supportedPairs: [
        { id: 'fr-ja', base: { code: 'fr', name: 'FR Supported' }, target: { code: 'ja', name: 'Japanese' } },
      ],
      activePair: {
        id: 'ja-ko',
        base: { code: 'ja', name: 'JA Active' },
        target: { code: 'ko', name: 'Korean' },
      },
    });

    assert.deepEqual(
      profiles.map((p) => `${p.code}:${p.name}`),
      ['en:English', 'es:Spanish', 'fr:French', 'ja:Japanese', 'ko:Korean'],
    );
  });

  it('renderProfileOptionsHtml escapes markup and applies selected attribute when requested', () => {
    const profiles = [
      { code: 'en', name: 'English & <US>' },
      { code: 'es', name: 'Spanish "ES"' },
    ];

    assert.equal(
      renderProfileOptionsHtml(profiles),
      '<option value="en">English &amp; &lt;US&gt;</option><option value="es">Spanish &quot;ES&quot;</option>',
    );

    assert.equal(
      renderProfileOptionsHtml(profiles, 'es'),
      '<option value="en">English &amp; &lt;US&gt;</option><option value="es" selected>Spanish &quot;ES&quot;</option>',
    );
  });

  it('syncProfileSelectElements skips redundant innerHTML writes and aligns value and dataset.current', () => {
    const baseSelect = makeControl('select', { id: 'pair-base' });
    const targetSelect = makeControl('select', { id: 'pair-target' });
    const args = {
      baseSelect,
      targetSelect,
      availableProfiles: [{ code: 'en', name: 'English' }],
      availablePairs: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }],
      supportedPairs: [{ id: 'es-de', base: { code: 'es', name: 'Spanish' }, target: { code: 'de', name: 'German' } }],
      activePair: { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      activeBase: 'en',
      activeTarget: 'es',
    };

    syncProfileSelectElements(args);
    assert.equal(baseSelect.innerHtmlWrites, 1);
    assert.equal(targetSelect.innerHtmlWrites, 1);
    assert.equal(baseSelect.dataset.profiles, 'en:English|es:Spanish|de:German');
    assert.equal(targetSelect.dataset.profiles, 'en:English|es:Spanish|de:German');
    assert.equal(baseSelect.value, 'en');
    assert.equal(targetSelect.value, 'es');
    assert.equal(baseSelect.dataset.current, 'en');
    assert.equal(targetSelect.dataset.current, 'es');

    // Second sync with same profiles but different active pair skips innerHTML writes
    syncProfileSelectElements({ ...args, activeBase: 'de', activeTarget: 'en' });
    assert.equal(baseSelect.innerHtmlWrites, 1);
    assert.equal(targetSelect.innerHtmlWrites, 1);
    assert.equal(baseSelect.value, 'de');
    assert.equal(targetSelect.value, 'en');
    assert.equal(baseSelect.dataset.current, 'de');
    assert.equal(targetSelect.dataset.current, 'en');
  });

  it('shell syncLanguageLabels includes supportedPairs profiles matching collectLanguageProfiles', () => {
    const prevDoc = globalThis.document;
    const baseSelect = makeControl('select', { id: 'pair-base' });
    const targetSelect = makeControl('select', { id: 'pair-target' });
    const byId = new Map([
      ['pair-base', baseSelect],
      ['pair-target', targetSelect],
    ]);
    globalThis.document = {
      title: 'Diglota',
      documentElement: { lang: 'en' },
      getElementById: (id) => byId.get(id) || null,
    };

    try {
      hydrateLanguage({
        active: 'en-es',
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'ja', name: 'Japanese' },
        ],
        pairs: [{ id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } }],
      });
      syncLanguageLabels();
      const expected = collectLanguageProfiles().map((p) => `${p.code}:${p.name}`).join('|');
      assert.equal(baseSelect.dataset.profiles, expected);
      assert.equal(targetSelect.dataset.profiles, expected);
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it('bindPairSwitcher handles busy locking, rollback, auto-swap, swap clicks, and hooks', async () => {
    hydrateLanguage({
      active: 'en-es',
      profiles: [
        { code: 'en', name: 'English' },
        { code: 'es', name: 'Spanish' },
        { code: 'fr', name: 'French' },
        { code: 'ja', name: 'Japanese' },
      ],
      pairs: [
        { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      ],
    });

    const baseSelect = makeControl('select', { id: 'b', value: 'en', dataset: { current: 'en' } });
    const targetSelect = makeControl('select', { id: 't', value: 'es', dataset: { current: 'es' } });
    const swapButton = makeControl('button', { id: 's' });

    const events = [];
    let releaseSwitch = null;
    const switchPair = async (pairId) => {
      events.push(`switch:${pairId}`);
      if (releaseSwitch === 'HOLD') {
        await new Promise((resolve) => { releaseSwitch = resolve; });
      }
      const [b, t] = pairId.split('-');
      hydrateLanguage({
        active: pairId,
        profiles: [
          { code: 'en', name: 'English' },
          { code: 'es', name: 'Spanish' },
          { code: 'fr', name: 'French' },
          { code: 'ja', name: 'Japanese' },
        ],
        pairs: [{ id: pairId, base: { code: b, name: b }, target: { code: t, name: t } }],
      });
    };

    const switcher = bindPairSwitcher({
      baseSelect,
      targetSelect,
      swapButton,
      switchPair,
      onBeforeSwitch: (pairId, meta) => events.push(`before:${pairId}:${meta.source}`),
      onAfterSwitch: (pairId, meta) => events.push(`after:${pairId}:${meta.source}`),
      onError: (err, pairId) => events.push(`error:${pairId}:${err.message}`),
      onFinally: ({ nextPairId, meta, succeeded }) => events.push(`finally:${nextPairId}:${meta.source}:${succeeded}`),
    });

    // 1. Target select change with busy guard and busy rollback
    releaseSwitch = 'HOLD';
    targetSelect.value = 'ja';
    targetSelect.dispatch('change');
    await Promise.resolve();

    assert.equal(baseSelect.disabled, false);
    assert.equal(targetSelect.disabled, false);
    assert.equal(swapButton.disabled, false);
    assert.equal(baseSelect.getAttribute('aria-disabled'), 'true');
    assert.equal(targetSelect.getAttribute('aria-busy'), 'true');
    assert.equal(swapButton.getAttribute('aria-disabled'), 'true');

    // Unauthorized select edits while busy roll back to inFlightPairValues
    baseSelect.value = 'fr';
    baseSelect.dispatch('change');
    assert.equal(baseSelect.value, 'en');

    targetSelect.value = 'fr';
    targetSelect.dispatch('change');
    assert.equal(targetSelect.value, 'ja');

    // Duplicate swap click while busy is ignored
    swapButton.dispatch('click');
    assert.deepEqual(events, ['before:en-ja:target', 'switch:en-ja']);

    releaseSwitch();
    await new Promise((r) => setTimeout(r, 15));

    assert.equal(baseSelect.getAttribute('aria-disabled'), null);
    assert.equal(targetSelect.getAttribute('aria-busy'), null);
    assert.equal(baseSelect.value, 'en');
    assert.equal(targetSelect.value, 'ja');
    assert.equal(targetSelect.dataset.current, 'ja');

    // 2. Auto-swap when base equals target
    baseSelect.value = 'ja';
    baseSelect.dispatch('change');
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(baseSelect.value, 'ja');
    assert.equal(targetSelect.value, 'en');
    assert.ok(events.includes('switch:ja-en'));

    // 3. Auto-swap when target equals base
    targetSelect.value = 'ja';
    targetSelect.dispatch('change');
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(baseSelect.value, 'en');
    assert.equal(targetSelect.value, 'ja');
    assert.ok(events.includes('after:en-ja:target'));

    // 4. Swap button click optimistically updates selects
    releaseSwitch = 'HOLD';
    swapButton.dispatch('click');
    await Promise.resolve();
    assert.equal(baseSelect.value, 'ja');
    assert.equal(targetSelect.value, 'en');
    releaseSwitch();
    await new Promise((r) => setTimeout(r, 15));
    assert.ok(events.includes('after:ja-en:swap'));

    // 5. Programmatic switchTo with preflight metadata
    const ok = await switcher.switchTo('fr-es', { source: 'preflight' });
    assert.equal(ok, true);
    assert.equal(baseSelect.value, 'fr');
    assert.equal(targetSelect.value, 'es');
    assert.ok(events.includes('finally:fr-es:preflight:true'));
  });

  it('bindPairSwitcher rolls back selects and clears busy state on switch error', async () => {
    hydrateLanguage({
      active: 'en-es',
      profiles: [
        { code: 'en', name: 'English' },
        { code: 'es', name: 'Spanish' },
        { code: 'fr', name: 'French' },
      ],
      pairs: [
        { id: 'en-es', base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
      ],
    });

    const baseSelect = makeControl('select', { id: 'b', value: 'en', dataset: { current: 'en' } });
    const targetSelect = makeControl('select', { id: 't', value: 'es', dataset: { current: 'es' } });
    const swapButton = makeControl('button', { id: 's' });

    const errors = [];
    const finallyCalls = [];
    const switcher = bindPairSwitcher({
      baseSelect,
      targetSelect,
      swapButton,
      switchPair: async () => {
        throw new Error('backend offline');
      },
      onError: (err, pairId, meta) => errors.push({ message: err.message, pairId, source: meta.source }),
      onFinally: (info) => finallyCalls.push(info),
    });

    const ok = await switcher.switchTo('fr-en', { source: 'preflight' });
    assert.equal(ok, false);
    assert.equal(baseSelect.value, 'en');
    assert.equal(targetSelect.value, 'es');
    assert.equal(baseSelect.dataset.current, 'en');
    assert.equal(targetSelect.dataset.current, 'es');
    assert.equal(baseSelect.getAttribute('aria-disabled'), null);
    assert.equal(targetSelect.getAttribute('aria-busy'), null);
    assert.equal(swapButton.getAttribute('aria-disabled'), null);
    assert.deepEqual(errors, [{ message: 'backend offline', pairId: 'fr-en', source: 'preflight' }]);
    assert.equal(finallyCalls.length, 1);
    assert.equal(finallyCalls[0].succeeded, false);
  });
});
