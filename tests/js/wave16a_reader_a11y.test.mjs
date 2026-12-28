import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { APP_EVENTS, onReaderPairChanged } from '../../packages/ui/static/js/lib/events.js';
import { hydrateLanguage, activeReadingAids } from '../../packages/ui/static/js/lib/language.js';
import {
  applyPrefs,
  getEffectiveReadingAidPair,
  setReaderPair,
} from '../../packages/ui/static/js/lib/state.js';
import { syncAdaptiveRubyTriggers } from '../../packages/ui/static/js/components/adaptive-prose.js';
import { syncShellPrefs } from '../../packages/ui/static/js/components/shell.js';
import { renderAnnotatedText, renderRail } from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import {
  applyFocusSaveButtonState,
  focusSaveButtonState,
  hydrateInlineIpaCuesForState,
  normalizeKnownStages,
  syncSavedFocusButtons,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';
import { cacheLocalEntry, invalidateGlossary } from '../../packages/ui/static/js/lib/glossary-cache.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['en-US'],
  reading_aids: [],
};

const ES_PROFILE = {
  code: 'es',
  name: 'Spanish',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['es-ES'],
  reading_aids: [],
};

const JA_PROFILE = {
  code: 'ja',
  name: 'Japanese',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  tts_locales: ['ja-JP'],
  reading_aids: [
    {
      id: 'furigana',
      kind: 'ruby',
      label: 'Furigana',
      default_mode: 'adaptive',
      modes: ['adaptive', 'all', 'off'],
      lang: 'ja',
      role: 'target',
    },
  ],
};

const FR_PROFILE = {
  code: 'fr',
  name: 'French',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['fr-FR'],
  reading_aids: [
    {
      id: 'ipa',
      kind: 'phonetic',
      label: 'IPA',
      default_mode: 'off',
      modes: ['on', 'off'],
      lang: 'fr',
      role: 'target',
    },
  ],
};

const EN_ES = { id: 'en-es', base: EN_PROFILE, target: ES_PROFILE, reading_aids: [] };
const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE, reading_aids: JA_PROFILE.reading_aids };
const JA_EN = {
  id: 'ja-en',
  base: JA_PROFILE,
  target: EN_PROFILE,
  reading_aids: [{ ...JA_PROFILE.reading_aids[0], role: 'base' }],
};
const EN_FR = { id: 'en-fr', base: EN_PROFILE, target: FR_PROFILE, reading_aids: FR_PROFILE.reading_aids };

function createMockClassList(initial = []) {
  const set = new Set(initial);
  return {
    set,
    add(...names) { names.forEach((n) => set.add(n)); },
    remove(...names) { names.forEach((n) => set.delete(n)); },
    toggle(name, force) {
      const next = force === undefined ? !set.has(name) : Boolean(force);
      if (next) set.add(name); else set.delete(name);
      return next;
    },
    contains(name) { return set.has(name); },
  };
}

describe('Wave 16A: reader aids accessibility, cross-pair context, and shared peek controls', () => {
  const origDoc = globalThis.document;
  const origWin = globalThis.window;

  beforeEach(() => {
    hydrateLanguage({
      active: 'en-es',
      pairs: [EN_ES, EN_JA, JA_EN, EN_FR],
      profiles: [EN_PROFILE, ES_PROFILE, JA_PROFILE, FR_PROFILE],
    });
    setReaderPair(null);
    invalidateGlossary();
  });

  afterEach(() => {
    setReaderPair(null);
    invalidateGlossary();
    if (origDoc === undefined) delete globalThis.document;
    else globalThis.document = origDoc;
    if (origWin === undefined) delete globalThis.window;
    else globalThis.window = origWin;
  });

  it('sets WCAG 2.5.3 matching aria-label and title on Focus Rail Saved buttons across renderRail and syncSavedFocusButtons', () => {
    assert.deepEqual(focusSaveButtonState('el barrio', false), {
      text: 'Save',
      title: 'Save to your deck',
      ariaLabel: 'Save el barrio to your deck',
      disabled: false,
    });
    assert.deepEqual(focusSaveButtonState('el barrio', true), {
      text: 'Saved',
      title: 'Saved in your deck',
      ariaLabel: 'Saved el barrio in your deck',
      disabled: true,
    });

    const stages = normalizeKnownStages({ lemmas: { 'el barrio': 'young' } });
    const savedSet = new Set(['el barrio']);
    const railHtml = renderRail(
      {
        slug: 'demo',
        blocks: [],
        focus: [
          { es: 'el barrio', en: 'the neighborhood' },
          { es: 'la ventana', en: 'the window' },
        ],
      },
      EN_ES,
      stages,
      savedSet,
    );

    assert.ok(
      railHtml.includes('title="Saved in your deck" aria-label="Saved el barrio in your deck"'),
      'Saved button must have aria-label starting with Saved',
    );
    assert.ok(
      railHtml.includes('title="Save to your deck" aria-label="Save la ventana to your deck"'),
      'Unsaved button must have aria-label starting with Save',
    );

    // syncSavedFocusButtons updates aria-label, title, disabled, and textContent together
    const attrs = new Map([['aria-label', 'Save la ventana to your deck']]);
    const btn = {
      disabled: false,
      textContent: 'Save',
      title: 'Save to your deck',
      dataset: { saveTerm: 'la ventana' },
      setAttribute(k, v) { attrs.set(k, String(v)); },
      getAttribute(k) { return attrs.get(k) ?? null; },
      removeAttribute(k) { attrs.delete(k); },
    };
    const root = { querySelectorAll: () => [btn] };
    syncSavedFocusButtons(
      { knownStages: normalizeKnownStages({ lemmas: { 'la ventana': 'new' } }), saved: new Set(['la ventana']) },
      EN_ES,
      root,
    );
    assert.equal(btn.disabled, false);
    assert.equal(btn.getAttribute('aria-disabled'), 'true');
    assert.equal(btn.textContent, 'Saved');
    assert.equal(btn.title, 'Saved in your deck');
    assert.equal(btn.getAttribute('aria-label'), 'Saved la ventana in your deck');

    // applyFocusSaveButtonState helper works cleanly
    applyFocusSaveButtonState(btn, 'casa', true);
    assert.equal(btn.getAttribute('aria-label'), 'Saved casa in your deck');
  });

  it('exposes setReaderPair, getEffectiveReadingAidPair, READER_PAIR_CHANGED, and applies body.has-ruby-active for cross-pair CJK articles', () => {
    const events = [];
    const listeners = new Map();
    globalThis.window = {
      addEventListener(type, fn) {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type).add(fn);
      },
      removeEventListener(type, fn) {
        listeners.get(type)?.delete(fn);
      },
      dispatchEvent(ev) {
        events.push(ev);
        for (const fn of [...(listeners.get(ev.type) || [])]) fn(ev);
      },
    };
    const bodyClasses = createMockClassList();
    globalThis.document = {
      documentElement: { style: { setProperty() {} } },
      body: { classList: bodyClasses },
      querySelector: () => null,
      querySelectorAll: () => [],
    };

    const observed = [];
    const unsub = onReaderPairChanged((ev) => observed.push(ev.detail));

    assert.equal(APP_EVENTS.READER_PAIR_CHANGED, 'diglota:reader-pair-changed');
    assert.equal(getEffectiveReadingAidPair().id, 'en-es');
    assert.equal(activeReadingAids(getEffectiveReadingAidPair()).length, 0);

    // Mount cross-pair Japanese article while global pair remains en-es
    setReaderPair(EN_JA);
    assert.equal(getEffectiveReadingAidPair().id, 'en-ja');
    assert.equal(observed.length, 1);
    assert.equal(observed[0].pairId, 'en-ja');

    applyPrefs();
    assert.equal(bodyClasses.contains('aid-furigana-adaptive'), true);
    assert.equal(bodyClasses.contains('has-ruby-active'), true);

    // Leave cross-pair article -> restores global en-es pair and clears has-ruby-active
    setReaderPair(null);
    assert.equal(getEffectiveReadingAidPair().id, 'en-es');
    assert.equal(observed.length, 2);
    assert.equal(observed[1].pairId, null);

    applyPrefs();
    assert.equal(bodyClasses.contains('aid-furigana-adaptive'), false);
    assert.equal(bodyClasses.contains('has-ruby-active'), false);

    unsub();
  });

  it('omits bare tabindex="0" on base <ruby> unless adaptive hiding is active, and syncs button role/aria attributes dynamically', () => {
    const bodyClasses = createMockClassList();
    const attrs = new Map();
    const rubyClasses = createMockClassList(['aid-furigana']);
    const baseRubyEl = {
      classList: rubyClasses,
      textContent: '東京',
      dataset: {},
      setAttribute(k, v) { attrs.set(k, String(v)); },
      getAttribute(k) { return attrs.get(k) ?? null; },
      removeAttribute(k) { attrs.delete(k); },
      hasAttribute(k) { return attrs.has(k); },
    };

    globalThis.document = {
      documentElement: { style: { setProperty() {} } },
      body: { classList: bodyClasses },
      querySelector: () => null,
      querySelectorAll: (sel) => (sel === '#prose .en ruby' ? [baseRubyEl] : []),
    };

    // Non-adaptive mode: no tabindex="0" on base <ruby>
    const htmlOff = renderAnnotatedText('東京', [{ start: 0, end: 2, aid: 'とうきょう' }], {
      isTarget: false,
      lang: 'ja',
      knownStages: null,
      savedSet: new Set(),
      pair: JA_EN,
    });
    assert.ok(!htmlOff.includes('tabindex="0"'), 'base ruby must not carry bare tabindex="0" when adaptive hiding is off');
    assert.ok(!htmlOff.includes('role="button"'));

    // Adaptive mode active: base <ruby> exposes tabindex="0", role="button", aria-expanded, and aria-label
    bodyClasses.add('aid-furigana-adaptive');
    const htmlAdaptive = renderAnnotatedText('東京', [{ start: 0, end: 2, aid: 'とうきょう' }], {
      isTarget: false,
      lang: 'ja',
      knownStages: null,
      savedSet: new Set(),
      pair: JA_EN,
    });
    assert.ok(htmlAdaptive.includes('tabindex="0"'));
    assert.ok(htmlAdaptive.includes('role="button"'));
    assert.ok(htmlAdaptive.includes('aria-expanded="false"'));
    assert.ok(htmlAdaptive.includes('aria-label="Toggle furigana reading for 東京"'));

    // Dynamic sync via syncShellPrefs / syncAdaptiveRubyTriggers
    syncAdaptiveRubyTriggers(globalThis.document);
    assert.equal(attrs.get('tabindex'), '0');
    assert.equal(attrs.get('role'), 'button');
    assert.equal(attrs.get('aria-expanded'), 'false');
    assert.equal(attrs.get('aria-label'), 'Toggle furigana reading for 東京');

    // Switching back to non-adaptive removes focusability and role
    syncShellPrefs({
      theme: 'paper',
      size: 19.5,
      readingMode: 'bilingual',
      glossMode: 'adaptive',
      readingAids: JA_EN.reading_aids,
      getReadingAidMode: () => 'all',
    });
    assert.equal(attrs.has('tabindex'), false);
    assert.equal(attrs.has('role'), false);
    assert.equal(attrs.has('aria-expanded'), false);
    assert.equal(attrs.has('aria-label'), false);
  });

  it('emits data-aid-base on base <ruby> and skips ruby DOM scans on unrelated preference changes', () => {
    const bodyClasses = createMockClassList();
    let queryCount = 0;
    let cloneCount = 0;
    let attrWriteCount = 0;
    const attrs = new Map();
    const rubyClasses = createMockClassList(['aid-furigana']);
    const baseRubyEl = {
      classList: rubyClasses,
      textContent: '東京',
      dataset: { aidBase: '東京' },
      cloneNode() {
        cloneCount += 1;
        return { querySelectorAll: () => [], textContent: '東京' };
      },
      setAttribute(k, v) {
        attrWriteCount += 1;
        attrs.set(k, String(v));
      },
      getAttribute(k) { return attrs.get(k) ?? null; },
      removeAttribute(k) {
        attrWriteCount += 1;
        attrs.delete(k);
      },
      hasAttribute(k) { return attrs.has(k); },
    };
    const proseEl = {
      id: 'prose',
      dataset: { adaptiveRubyKey: '' },
    };

    globalThis.document = {
      documentElement: { style: { setProperty() {} } },
      body: { classList: bodyClasses },
      querySelector: (sel) => (sel === '#prose' ? proseEl : null),
      querySelectorAll: (sel) => {
        if (sel === '#prose .en ruby') {
          queryCount += 1;
          return [baseRubyEl];
        }
        return [];
      },
    };

    // renderAnnotatedText emits data-aid-base regardless of adaptive mode
    const htmlOff = renderAnnotatedText('東京', [{ start: 0, end: 2, aid: 'とうきょう' }], {
      isTarget: false,
      lang: 'ja',
      knownStages: null,
      savedSet: new Set(),
      pair: JA_EN,
    });
    assert.ok(htmlOff.includes('data-aid-base="東京"'));

    // Unrelated preference updates (theme, size, readingMode, glossMode) with adaptive mode unchanged
    // must perform 0 #prose .en ruby queries, 0 cloneNode calls, and 0 attribute writes.
    for (const size of [18, 19, 20, 21, 22]) {
      syncShellPrefs({
        theme: size % 2 === 0 ? 'paper' : 'sepia',
        size,
        readingMode: 'bilingual',
        glossMode: 'adaptive',
        readingAids: JA_EN.reading_aids,
        getReadingAidMode: () => 'all',
      });
    }
    assert.equal(queryCount, 0, 'unrelated pref updates must not query #prose .en ruby');
    assert.equal(cloneCount, 0, 'unrelated pref updates must not clone ruby nodes');
    assert.equal(attrWriteCount, 0, 'unrelated pref updates must not write ruby attributes');

    // Enabling adaptive mode syncs once using data-aid-base with 0 cloneNode calls
    syncShellPrefs({
      theme: 'paper',
      size: 20,
      readingMode: 'bilingual',
      glossMode: 'adaptive',
      readingAids: JA_EN.reading_aids,
      getReadingAidMode: () => 'adaptive',
    });
    assert.equal(queryCount, 1);
    assert.equal(cloneCount, 0);
    assert.equal(attrWriteCount, 4);
    assert.equal(proseEl.dataset.adaptiveRubyKey, 'furigana');

    // Subsequent unrelated preference update while adaptive stays active performs 0 scans and 0 writes
    syncShellPrefs({
      theme: 'night',
      size: 23,
      readingMode: 'fade',
      glossMode: 'off',
      readingAids: JA_EN.reading_aids,
      getReadingAidMode: () => 'adaptive',
    });
    assert.equal(queryCount, 1);
    assert.equal(cloneCount, 0);
    assert.equal(attrWriteCount, 4);

    // Direct idempotent call to syncAdaptiveRubyTriggers writes 0 attributes when already up to date
    syncAdaptiveRubyTriggers(globalThis.document);
    assert.equal(queryCount, 2);
    assert.equal(cloneCount, 0);
    assert.equal(attrWriteCount, 4);
  });

  it('sets aria-hidden="true" on injected .ipa-cue elements in hydrateInlineIpaCuesForState', () => {
    const inserted = [];
    const wordEl = {
      dataset: { word: 'bonjour' },
      nextElementSibling: null,
      insertAdjacentElement(pos, el) { inserted.push({ pos, el }); },
    };
    const proseEl = {
      querySelectorAll: (sel) => (sel === '.w' ? [wordEl] : []),
    };

    globalThis.document = {
      createElement(tag) {
        const attrs = new Map();
        return {
          tagName: tag.toUpperCase(),
          className: '',
          textContent: '',
          setAttribute(k, v) { attrs.set(k, String(v)); },
          getAttribute(k) { return attrs.get(k) ?? null; },
        };
      },
    };

    cacheLocalEntry(
      'bonjour',
      { term: 'bonjour', lemma: 'bonjour', gloss: 'hello', ipa: '/bɔ̃ʒuʁ/', source: 'your deck' },
      'fr-demo',
      { pair: 'en-fr', activePair: 'en-es', skipGlobalGlossary: true },
    );

    hydrateInlineIpaCuesForState('fr-demo', { pair: EN_FR, article: { slug: 'fr-demo' } }, { pair: EN_FR, prose: proseEl });
    assert.equal(inserted.length, 1);
    assert.equal(inserted[0].el.className, 'ipa-cue');
    assert.equal(inserted[0].el.getAttribute('aria-hidden'), 'true');
  });

  it('includes CSS rules for .aid-peek and top-anchored voices-popover-open toasts', () => {
    const css = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
    assert.ok(css.includes('body.gloss-adaptive .prose .gloss.gloss-known.aid-peek'));
    assert.ok(css.includes('body.aid-furigana-adaptive .w.stage-mature.aid-peek ruby.aid-furigana rt'));
    assert.ok(css.includes('body.aid-pinyin-adaptive .w.stage-mature.aid-peek ruby.aid-pinyin rt'));
    assert.ok(css.includes('body.aid-hanja-adaptive .w.stage-mature.aid-peek ruby.aid-hanja rt'));
    assert.ok(css.includes('body.aid-furigana-adaptive .en ruby.aid-furigana.aid-peek rt'));
    assert.ok(css.includes('body.voices-popover-open .toasts'));
    assert.ok(css.includes('body.is-reading.voices-popover-open .toasts'));
  });

  it('gates .gloss.gloss-known button semantics and tab stops on body.gloss-adaptive via syncAdaptiveGlossTriggers', async () => {
    const { syncAdaptiveGlossTriggers } = await import('../../packages/ui/static/js/components/adaptive-prose.js');
    const { refreshAdaptiveGlosses } = await import('../../packages/ui/static/js/views/reader/vocab-actions.js');

    const bodyClasses = new Set();
    const glossAttrs = new Map();
    const glossClasses = new Set(['gloss', 'gloss-known']);
    const glossEl = {
      dataset: { glossWord: 'casa', glossLookup: 'casa' },
      previousElementSibling: {
        classList: { contains: (c) => c === 'es' },
        textContent: 'casa',
        childNodes: [],
      },
      classList: {
        add: (...cs) => cs.forEach((c) => glossClasses.add(c)),
        remove: (...cs) => cs.forEach((c) => glossClasses.delete(c)),
        toggle: (c, force) => {
          if (force) glossClasses.add(c);
          else glossClasses.delete(c);
        },
        contains: (c) => glossClasses.has(c),
      },
      setAttribute(k, v) { glossAttrs.set(k, String(v)); },
      getAttribute(k) { return glossAttrs.get(k) ?? null; },
      removeAttribute(k) { glossAttrs.delete(k); },
    };

    const root = {
      id: 'prose',
      querySelectorAll: (sel) => (sel === '.gloss.gloss-known' || sel === '.gloss' ? [glossEl] : []),
    };

    globalThis.document = {
      body: {
        classList: {
          add: (...cs) => cs.forEach((c) => bodyClasses.add(c)),
          remove: (...cs) => cs.forEach((c) => bodyClasses.delete(c)),
          contains: (c) => bodyClasses.has(c),
        },
      },
      querySelectorAll: root.querySelectorAll,
    };

    // 1. In gloss-all mode (no body.gloss-adaptive): no role="button", tabindex, or aria-expanded
    bodyClasses.clear();
    syncAdaptiveGlossTriggers(root);
    assert.equal(glossEl.getAttribute('role'), null);
    assert.equal(glossEl.getAttribute('tabindex'), null);
    assert.equal(glossEl.getAttribute('aria-expanded'), null);
    assert.equal(glossEl.getAttribute('aria-label'), null);

    // 2. Switching to gloss-adaptive adds button semantics + tabindex="0"
    bodyClasses.add('gloss-adaptive');
    syncAdaptiveGlossTriggers(root);
    assert.equal(glossEl.getAttribute('role'), 'button');
    assert.equal(glossEl.getAttribute('tabindex'), '0');
    assert.equal(glossEl.getAttribute('aria-expanded'), 'false');
    assert.equal(glossEl.getAttribute('aria-label'), 'Toggle gloss for casa');

    // 3. Switching back to gloss-all or gloss-off strips button semantics and clears peek state
    glossClasses.add('aid-peek');
    glossClasses.add('gloss-peek');
    bodyClasses.delete('gloss-adaptive');
    syncAdaptiveGlossTriggers(root);
    assert.equal(glossEl.getAttribute('role'), null);
    assert.equal(glossEl.getAttribute('tabindex'), null);
    assert.equal(glossEl.getAttribute('aria-expanded'), null);
    assert.equal(glossClasses.has('aid-peek'), false);
    assert.equal(glossClasses.has('gloss-peek'), false);

    // 4. refreshAdaptiveGlosses also respects body.gloss-adaptive
    const activeState = {
      knownStages: normalizeKnownStages({ lemmas: { casa: 'mature' } }),
      saved: new Set(['casa']),
      pair: EN_ES,
    };
    refreshAdaptiveGlosses(activeState, root);
    assert.equal(glossClasses.has('gloss-known'), true);
    assert.equal(glossEl.getAttribute('role'), null, 'gloss-all must not gain role="button" on refresh');

    bodyClasses.add('gloss-adaptive');
    refreshAdaptiveGlosses(activeState, root);
    assert.equal(glossEl.getAttribute('role'), 'button');
    assert.equal(glossEl.getAttribute('tabindex'), '0');
  });

  it('enforces Wave 24A Part 3 CSS contracts: 24px segmented buttons, no topbar order inversions, popup scroll-padding-top', () => {
    const styleCss = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
    const popupCss = fs.readFileSync(path.join(ROOT, 'packages/extension/popup.css'), 'utf8');

    // .segmented button meets 24x24 minimum target size
    assert.match(styleCss, /\.segmented button\s*\{[^}]*min-width:\s*24px;\s*min-height:\s*24px;/s);

    // No CSS order inversions inside .topbar media queries
    assert.doesNotMatch(styleCss, /\.topbar\s+\.tabs\s*\{[^}]*order:/s);
    assert.doesNotMatch(styleCss, /\.topbar-actions\s*\{[^}]*order:/s);

    // Extension popup has scroll-padding-top for sticky .head at normal width and resets it when unstuck on narrow widths
    assert.match(popupCss, /html,\s*body\s*\{[^}]*scroll-padding-top:\s*60px;/s);
    assert.match(popupCss, /@media\s*\(max-width:\s*376px\)\s*\{[\s\S]*html,\s*body\s*\{\s*scroll-padding-top:\s*12px;\s*\}/);
  });

  it('emits lang attributes on rail .vocab-reading and .vocab-hanja spans in Focus and Recycled vocabulary', () => {
    const railHtml = renderRail(
      {
        slug: 'ja-demo',
        blocks: [],
        focus: [
          { es: '東京', en: 'Tokyo', reading: 'とうきょう', hanja: '東京' },
        ],
        vocab: [
          { term: '市場', gloss: 'market', reading: 'いちば', hanja: '市場' },
        ],
      },
      EN_JA,
      null,
      new Set(),
    );

    assert.ok(
      railHtml.includes('<span class="reading-aid vocab-reading aid-furigana" lang="ja" dir="ltr">(とうきょう)</span>'),
      'Focus rail .vocab-reading must carry target lang attribute and aid class',
    );
    assert.ok(
      railHtml.includes('<span class="reading-aid vocab-hanja aid-hanja" lang="zh-Hant">(東京)</span>'),
      'Focus rail .vocab-hanja must carry lang="zh-Hant" and aid-hanja class',
    );
    assert.ok(
      railHtml.includes('<span class="reading-aid vocab-reading aid-furigana" lang="ja" dir="ltr">(いちば)</span>'),
      'Recycled rail .vocab-reading must carry target lang attribute and aid class',
    );
    assert.ok(
      railHtml.includes('<span class="reading-aid vocab-hanja aid-hanja" lang="zh-Hant">(市場)</span>'),
      'Recycled rail .vocab-hanja must carry lang="zh-Hant" and aid-hanja class',
    );
  });
});
