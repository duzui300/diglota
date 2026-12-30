import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { extractPlainText } from '../../packages/ui/static/js/lib/dom.js';
import { cacheLocalEntry, invalidateGlossary } from '../../packages/ui/static/js/lib/glossary-cache.js';
import { activeReadingAids, hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  buildReadingAidVisibilityCss,
  syncAdaptiveRubyTriggers,
} from '../../packages/ui/static/js/components/adaptive-prose.js';
import { buildEntryBodyHtml } from '../../packages/ui/static/js/components/lookup-entry-view.js';
import { syncShellPrefs } from '../../packages/ui/static/js/components/shell.js';
import { deckAidChipsHtml } from '../../packages/ui/static/js/views/cards/templates.js';
import { createRubyElement } from '../../packages/ui/static/js/views/reader/aid-dom.js';
import {
  hasHiddenAdaptiveRuby,
  hydrateInlineRubyAidsForState,
  rubyKindForElement,
} from '../../packages/ui/static/js/views/reader/aid-hydration.js';
import { renderRail } from '../../packages/ui/static/js/views/reader/prose-renderer.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [],
};

const KO_PROFILE = {
  code: 'ko',
  name: 'Korean',
  script: 'hangul',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [
    {
      id: 'romanization',
      kind: 'ruby',
      label: 'Romanization',
      default_mode: 'off',
      applies_to: 'both',
      modes: ['adaptive', 'all', 'off'],
      card_field: 'reading',
      card_lang: 'ko-Latn',
      hydrate_script_pattern: '[\\uac00-\\ud7af]',
      aid_script_pattern: '[A-Za-z]',
      base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
    },
    {
      id: 'hanja',
      kind: 'ruby',
      label: 'Hanja',
      default_mode: 'off',
      applies_to: 'both',
      modes: ['adaptive', 'all', 'off'],
      card_field: 'hanja',
      card_lang: 'zh-Hant',
      hydrate_script_pattern: '[\\uac00-\\ud7af]',
      aid_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
      base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
    },
  ],
};

const EN_KO = { id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE };
const KO_EN = { id: 'ko-en', base: KO_PROFILE, target: EN_PROFILE };

function createMockDoc() {
  const makeNode = (tagName) => {
    const attrs = new Map();
    const el = {
      tagName: String(tagName).toUpperCase(),
      nodeType: 1,
      className: '',
      dataset: {},
      childNodes: [],
      parentNode: null,
      ownerDocument: null,
      get children() {
        return this.childNodes.filter((c) => c.nodeType === 1);
      },
      get textContent() {
        return this.childNodes.map((c) => c.textContent || '').join('');
      },
      set textContent(val) {
        this.childNodes = val
          ? [{ nodeType: 3, textContent: String(val), parentNode: this, ownerDocument: this.ownerDocument }]
          : [];
      },
      setAttribute(name, value) {
        attrs.set(name, String(value));
        if (name === 'data-aid-base') this.dataset.aidBase = String(value);
      },
      getAttribute(name) {
        return attrs.has(name) ? attrs.get(name) : null;
      },
      hasAttribute(name) {
        return attrs.has(name);
      },
      removeAttribute(name) {
        attrs.delete(name);
      },
      appendChild(child) {
        if (child.parentNode && typeof child.parentNode.removeChild === 'function') {
          child.parentNode.removeChild(child);
        }
        child.parentNode = this;
        this.childNodes.push(child);
        return child;
      },
      insertBefore(newNode, refNode) {
        const idx = this.childNodes.indexOf(refNode);
        newNode.parentNode = this;
        if (idx >= 0) this.childNodes.splice(idx, 0, newNode);
        else this.childNodes.push(newNode);
        return newNode;
      },
      removeChild(child) {
        const idx = this.childNodes.indexOf(child);
        if (idx >= 0) {
          this.childNodes.splice(idx, 1);
          child.parentNode = null;
        }
        return child;
      },
      remove() {
        this.parentNode?.removeChild(this);
      },
      cloneNode(deep) {
        const copy = makeNode(this.tagName);
        copy.ownerDocument = this.ownerDocument;
        copy.className = this.className;
        copy.dataset = { ...this.dataset };
        if (deep) {
          for (const child of this.childNodes) {
            if (child.nodeType === 3) {
              copy.appendChild({ nodeType: 3, textContent: child.textContent, parentNode: null, ownerDocument: this.ownerDocument });
            } else {
              copy.appendChild(child.cloneNode(true));
            }
          }
        }
        return copy;
      },
      matchesSelector(sel) {
        const parts = sel.split(',').map((s) => s.trim()).filter(Boolean);
        return parts.some((part) => {
          if (part.startsWith('.')) {
            return String(this.className || '').split(/\s+/).includes(part.slice(1));
          }
          return this.tagName === part.toUpperCase();
        });
      },
      querySelector(sel) {
        return this.querySelectorAll(sel)[0] || null;
      },
      querySelectorAll(sel) {
        const out = [];
        const walk = (n) => {
          for (const child of n.childNodes || []) {
            if (child.nodeType === 1) {
              if (child.matchesSelector(sel)) out.push(child);
              walk(child);
            }
          }
        };
        walk(this);
        return out;
      },
    };
    return el;
  };

  const doc = {
    createElement(tag) {
      const el = makeNode(tag);
      el.ownerDocument = doc;
      return el;
    },
    createTextNode(text) {
      return { nodeType: 3, textContent: String(text), parentNode: null, ownerDocument: doc };
    },
  };
  return doc;
}

describe('Wave 51A: dual nested ruby hydration and per-aid CSS visibility', () => {
  const origDocument = globalThis.document;

  beforeEach(() => {
    hydrateLanguage({
      active: 'en-ko',
      pairs: [EN_KO, KO_EN],
      profiles: [EN_PROFILE, KO_PROFILE],
    });
    invalidateGlossary();
  });

  afterEach(() => {
    invalidateGlossary();
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
  });

  it('hydrates both romanization and hanja onto unannotated Korean words and wraps full & partial inline Hanja while preserving plain text', () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    cacheLocalEntry(
      '경제',
      { term: '경제', gloss: 'economy', reading: 'gyeongje', hanja: '經濟' },
      'ko-cafe',
      { pair: EN_KO },
    );
    cacheLocalEntry(
      '공원',
      { term: '공원', gloss: 'park', reading: 'gongwon', hanja: '公園' },
      'ko-cafe',
      { pair: EN_KO },
    );
    cacheLocalEntry(
      '안녕하세요',
      { term: '안녕하세요', gloss: 'hello', reading: 'annyeonghaseyo', hanja: '安寧' },
      'ko-cafe',
      { pair: EN_KO },
    );

    const prose = doc.createElement('div');
    prose.id = 'prose';

    // 1. Unannotated word: should receive both romanization and hanja
    const unannotatedWord = doc.createElement('span');
    unannotatedWord.className = 'w';
    unannotatedWord.dataset = { word: '경제' };
    unannotatedWord.appendChild(doc.createTextNode('경제'));
    prose.appendChild(unannotatedWord);

    // 2. Full-word inline Hanja: {공원|公園} -> should be wrapped with outer aid-romanization
    const fullHanjaWord = doc.createElement('span');
    fullHanjaWord.className = 'w';
    fullHanjaWord.dataset = { word: '공원' };
    fullHanjaWord.appendChild(createRubyElement('공원', '公園', 'hanja', doc));
    prose.appendChild(fullHanjaWord);

    // 3. Partial-word inline Hanja: {안녕|安寧}하세요 -> should be wrapped with outer aid-romanization
    const partialHanjaWord = doc.createElement('span');
    partialHanjaWord.className = 'w';
    partialHanjaWord.dataset = { word: '안녕하세요' };
    partialHanjaWord.appendChild(createRubyElement('안녕', '安寧', 'hanja', doc));
    partialHanjaWord.appendChild(doc.createTextNode('하세요'));
    prose.appendChild(partialHanjaWord);

    const hydrated = hydrateInlineRubyAidsForState(
      'ko-cafe',
      { article: { slug: 'ko-cafe' }, pair: EN_KO },
      { pair: EN_KO, prose, createRubyElement },
    );
    // 2 aids on 경제 + 1 romanization on 공원 + 1 romanization on 안녕하세요 = 4
    assert.equal(hydrated, 4);

    // Verify 경제 has both romanization and hanja rubies and plain text is intact
    const econRubies = unannotatedWord.querySelectorAll('ruby');
    assert.deepEqual(
      econRubies.map((r) => rubyKindForElement(r)).sort(),
      ['hanja', 'romanization'],
    );
    assert.equal(extractPlainText(unannotatedWord), '경제');

    // Verify 공원 has outer romanization wrapping inner hanja
    const parkOuter = fullHanjaWord.children[0];
    assert.equal(parkOuter.tagName, 'RUBY');
    assert.equal(parkOuter.className, 'aid-romanization');
    assert.equal(parkOuter.querySelectorAll('ruby').map((r) => r.className).includes('aid-hanja'), true);
    assert.equal(extractPlainText(fullHanjaWord), '공원');

    // Verify 안녕하세요 has outer romanization wrapping [inner hanja, "하세요"]
    const helloOuter = partialHanjaWord.children[0];
    assert.equal(helloOuter.tagName, 'RUBY');
    assert.equal(helloOuter.className, 'aid-romanization');
    assert.equal(helloOuter.childNodes[0].tagName, 'RUBY');
    assert.equal(helloOuter.childNodes[0].className, 'aid-hanja');
    assert.equal(helloOuter.childNodes[1].textContent, '하세요');
    const outerRt = helloOuter.children.find((c) => c.tagName === 'RT');
    assert.equal(outerRt?.textContent, 'annyeonghaseyo');
    assert.equal(extractPlainText(partialHanjaWord), '안녕하세요');

    // Re-running hydration is idempotent (0 new rubies)
    const secondRun = hydrateInlineRubyAidsForState(
      'ko-cafe',
      { article: { slug: 'ko-cafe' }, pair: EN_KO },
      { pair: EN_KO, prose, createRubyElement },
    );
    assert.equal(secondRun, 0);
  });

  it('hydrates both romanization and hanja on base-language Korean spans (ko-en)', () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    const reversePair = { ...KO_EN, id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE };
    cacheLocalEntry(
      '경제',
      { term: '경제', gloss: 'economy', reading: 'gyeongje', hanja: '經濟' },
      'ko-en-story',
      { pair: reversePair, role: 'base' },
    );
    cacheLocalEntry(
      '공원',
      { term: '공원', gloss: 'park', reading: 'gongwon', hanja: '公園' },
      'ko-en-story',
      { pair: reversePair, role: 'base' },
    );

    const prose = doc.createElement('div');
    const baseSpan = doc.createElement('bdi');
    baseSpan.className = 'en';
    baseSpan.appendChild(doc.createTextNode('경제 '));
    const existingHanja = createRubyElement('공원', '公園', 'hanja', doc);
    existingHanja.dataset.aidBase = '공원';
    baseSpan.appendChild(existingHanja);
    prose.appendChild(baseSpan);

    const hydrated = hydrateInlineRubyAidsForState(
      'ko-en-story',
      { article: { slug: 'ko-en-story' }, pair: KO_EN },
      { pair: KO_EN, prose, createRubyElement },
    );
    // 2 aids on 경제 + 1 romanization wrapping existing 공원 hanja = 3
    assert.equal(hydrated, 3);
    assert.equal(extractPlainText(baseSpan), '경제 공원');
    const rubies = baseSpan.querySelectorAll('ruby');
    assert.equal(rubies.filter((r) => rubyKindForElement(r) === 'romanization').length, 2);
    assert.equal(rubies.filter((r) => rubyKindForElement(r) === 'hanja').length, 2);
  });

  it('syncs per-aid body attributes without imperative .aid-mode-off toggling and exposes per-aid CSS & surface classes', () => {
    const classSet = new Set();
    const bodyAttrs = new Map();
    const mutatedAidEls = [];
    const headChildren = [];
    globalThis.document = {
      documentElement: { dataset: {}, style: { setProperty() {} }, setAttribute() {} },
      head: {
        appendChild: (node) => {
          headChildren.push(node);
          return node;
        },
      },
      createElement: (tag) => ({ tagName: String(tag).toUpperCase(), id: '', textContent: '' }),
      getElementById: (id) => headChildren.find((el) => el.id === id) || null,
      body: {
        classList: {
          add: (...cs) => cs.forEach((c) => classSet.add(c)),
          remove: (...cs) => cs.forEach((c) => classSet.delete(c)),
          toggle: (c, force) => (force ? classSet.add(c) : classSet.delete(c)),
          contains: (c) => classSet.has(c),
          [Symbol.iterator]: () => classSet[Symbol.iterator](),
        },
        get attributes() {
          return [...bodyAttrs.entries()].map(([name, value]) => ({ name, value }));
        },
        getAttribute: (k) => (bodyAttrs.has(k) ? bodyAttrs.get(k) : null),
        hasAttribute: (k) => bodyAttrs.has(k),
        setAttribute: (k, v) => bodyAttrs.set(k, v),
        removeAttribute: (k) => bodyAttrs.delete(k),
      },
      querySelector: () => null,
      querySelectorAll: (sel) => {
        if (sel === '.aid-hanja' || sel === '.aid-romanization') {
          return [{
            classList: {
              toggle: (cls, force) => mutatedAidEls.push({ sel, cls, force }),
            },
          }];
        }
        return [];
      },
    };

    const aids = activeReadingAids(EN_KO);
    syncShellPrefs({
      theme: 'paper',
      size: 18,
      readingMode: 'bilingual',
      glossMode: 'adaptive',
      readingAids: aids,
      getReadingAidMode: (aid) => (aid.id === 'romanization' ? 'all' : 'off'),
    });

    assert.equal(bodyAttrs.get('data-aid-romanization'), 'all');
    assert.equal(bodyAttrs.get('data-aid-hanja'), 'off');
    assert.equal(classSet.has('has-ruby-active'), true);
    assert.equal(classSet.has('has-dual-ruby-active'), false);
    assert.equal(mutatedAidEls.length, 0, 'shell.js must not imperatively toggle .aid-mode-off');

    const styleEl = headChildren.find((el) => el.id === 'diglota-reading-aid-rules');
    assert.ok(styleEl, 'shell.js should inject declarative per-aid stylesheet');
    for (const id of ['romanization', 'hanja']) {
      assert.ok(styleEl.textContent.includes(`body[data-aid-${id}="off"] ruby.aid-${id} > rt`));
      assert.ok(styleEl.textContent.includes(`body[data-aid-${id}="off"] .reading-aid.aid-${id}`));
      assert.ok(styleEl.textContent.includes(`body[data-aid-${id}="off"] .popover-aid.aid-${id}`));
      assert.ok(styleEl.textContent.includes(`body[data-aid-${id}="off"] .deck-aid.aid-${id}`));
      assert.ok(styleEl.textContent.includes(`body[data-aid-${id}="adaptive"] .w.stage-mature ruby.aid-${id} > rt`));
      assert.ok(styleEl.textContent.includes(`body[data-aid-${id}="adaptive"] .w.stage-mature.aid-peek ruby.aid-${id} > rt`));
    }

    // Enabling both target ruby aids toggles has-dual-ruby-active
    syncShellPrefs({
      theme: 'paper',
      size: 18,
      readingMode: 'bilingual',
      glossMode: 'adaptive',
      readingAids: aids,
      getReadingAidMode: () => 'all',
    });
    assert.equal(classSet.has('has-dual-ruby-active'), true);

    // Works declaratively for any ruby aid ID including synthetic aids
    const syntheticCss = buildReadingAidVisibilityCss(['furigana', 'pinyin', 'rtgs']);
    for (const id of ['furigana', 'pinyin', 'rtgs']) {
      assert.ok(syntheticCss.includes(`body[data-aid-${id}="off"] ruby.aid-${id} > rt`));
      assert.ok(syntheticCss.includes(`body[data-aid-${id}="adaptive"] .w.stage-mature ruby.aid-${id} > rt`));
    }

    // Verify all study surfaces emit per-aid classes for Korean romanization and hanja
    const popoverHtml = buildEntryBodyHtml(
      { reading: 'gongwon', hanja: '公園', gloss: 'park' },
      false,
      EN_KO,
    );
    assert.ok(popoverHtml.includes('popover-aid popover-reading aid-romanization'));
    assert.ok(popoverHtml.includes('popover-aid popover-hanja aid-hanja'));

    const railHtml = renderRail(
      {
        slug: 'ko-cafe',
        blocks: [],
        focus: [{ es: '공원', en: 'park', reading: 'gongwon', hanja: '公園' }],
        vocab: [{ term: '경제', gloss: 'economy', reading: 'gyeongje', hanja: '經濟' }],
      },
      EN_KO,
    );
    assert.ok(railHtml.includes('reading-aid vocab-reading aid-romanization'));
    assert.ok(railHtml.includes('reading-aid vocab-hanja aid-hanja'));

    const deckHtml = deckAidChipsHtml({ reading: 'gongwon', hanja: '公園' }, EN_KO);
    assert.ok(deckHtml.includes('deck-aid aid-romanization'));
    assert.ok(deckHtml.includes('deck-aid aid-hanja'));

    // Verify style.css stays aid-ID-agnostic and provides dual-ruby layout rules
    const css = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
    assert.equal(css.includes('aid-mode-off'), false, 'imperative .aid-mode-off CSS rules should be removed');
    assert.equal(/body\[data-aid-(?:furigana|pinyin|hanja|tashkeel)/i.test(css), false);
    assert.ok(css.includes('body.has-dual-ruby-active .prose { line-height: 2.5; }'));
    assert.ok(css.includes('body.has-dual-ruby-active .prose ruby ruby'));
    assert.ok(css.includes('ruby-position: under;'));
  });

  it('hasHiddenAdaptiveRuby and syncAdaptiveRubyTriggers inspect all nested ruby descendants', () => {
    const doc = createMockDoc();
    const bodyClasses = new Set(['aid-romanization-all', 'aid-hanja-adaptive']);
    globalThis.document = {
      body: {
        classList: {
          contains: (c) => bodyClasses.has(c),
          [Symbol.iterator]: () => bodyClasses[Symbol.iterator](),
        },
      },
    };

    // Mature target word with outer romanization (all) and inner hanja (adaptive)
    const wordEl = doc.createElement('span');
    wordEl.className = 'w stage-mature';
    wordEl.classList = {
      contains: (c) => wordEl.className.split(/\s+/).includes(c),
    };
    const outerRuby = doc.createElement('ruby');
    outerRuby.className = 'aid-romanization';
    const innerRuby = createRubyElement('안녕', '安寧', 'hanja', doc);
    outerRuby.appendChild(innerRuby);
    outerRuby.appendChild(doc.createTextNode('하세요'));
    const rt = doc.createElement('rt');
    rt.className = 'reading-aid';
    rt.textContent = 'annyeonghaseyo';
    outerRuby.appendChild(rt);
    wordEl.appendChild(outerRuby);

    // Outer ruby is romanization (all), inner ruby is hanja (adaptive) -> must return true
    assert.equal(hasHiddenAdaptiveRuby(wordEl), true);

    // Base .en nested ruby: outer romanization (all), inner hanja (adaptive)
    const prose = doc.createElement('div');
    prose.id = 'prose';
    const baseSpan = doc.createElement('bdi');
    baseSpan.className = 'en';
    const baseOuter = doc.createElement('ruby');
    baseOuter.className = 'aid-romanization';
    baseOuter.dataset = { aidBase: '공원' };
    const baseInner = createRubyElement('공원', '公園', 'hanja', doc);
    baseOuter.appendChild(baseInner);
    const baseRt = doc.createElement('rt');
    baseRt.textContent = 'gongwon';
    baseOuter.appendChild(baseRt);
    baseSpan.appendChild(baseOuter);
    prose.appendChild(baseSpan);

    const mockRoot = {
      id: 'prose',
      dataset: {},
      querySelectorAll: (sel) => (sel === '.en ruby' ? [baseOuter, baseInner] : []),
    };
    syncAdaptiveRubyTriggers(mockRoot);

    assert.equal(baseOuter.getAttribute('tabindex'), '0');
    assert.equal(baseOuter.getAttribute('role'), 'button');
    assert.equal(baseOuter.getAttribute('aria-expanded'), 'false');
    assert.equal(baseOuter.getAttribute('aria-label'), 'Toggle hanja reading for 공원');
    assert.equal(baseInner.hasAttribute('role'), false, 'nested inner ruby must not become a nested button');
    assert.equal(baseInner.hasAttribute('tabindex'), false);
  });
});
