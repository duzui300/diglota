import assert from 'node:assert/strict';
import { afterEach, beforeEach, describe, it } from 'node:test';

import {
  cacheLocalEntry,
  ensureGlossary,
  invalidateGlossary,
  localEntry,
  preloadArticleGlossary,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language-state.js';
import {
  extractAidText,
  hydrateInlineRubyAidsForState,
  lookupHydrationAid,
} from '../../packages/ui/static/js/views/reader/aid-hydration.js';
import { createRubyElement } from '../../packages/ui/static/js/views/reader/aid-dom.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [],
};

const JA_PROFILE = {
  code: 'ja',
  name: 'Japanese',
  script: 'kana',
  direction: 'ltr',
  word_spaced: false,
  reading_aids: [
    {
      id: 'furigana',
      kind: 'ruby',
      label: 'Furigana',
      default_mode: 'adaptive',
      applies_to: 'both',
      modes: ['off', 'adaptive', 'all'],
      card_field: 'reading',
      hydrate_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf\\u3005]',
      split_trailing_okurigana: true,
      aid_script_pattern: '[\\u3040-\\u309f\\u30a0-\\u30ff]',
    },
  ],
};

const ZH_PROFILE = {
  code: 'zh',
  name: 'Chinese',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  reading_aids: [
    {
      id: 'pinyin',
      kind: 'ruby',
      label: 'Pinyin',
      default_mode: 'adaptive',
      applies_to: 'both',
      modes: ['off', 'adaptive', 'all'],
      card_field: 'reading',
      aid_script_pattern: '[A-Za-z\\u00c0-\\u024f\\u1e00-\\u1eff]',
      base_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
    },
  ],
};

const KO_PROFILE = {
  code: 'ko',
  name: 'Korean',
  script: 'hangul',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [
    {
      id: 'hanja',
      kind: 'ruby',
      label: 'Hanja',
      default_mode: 'off',
      applies_to: 'both',
      modes: ['off', 'adaptive', 'all'],
      card_field: 'hanja',
      aid_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
      base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
    },
  ],
};

const JA_ZH = { id: 'ja-zh', base: JA_PROFILE, target: ZH_PROFILE };
const ZH_JA = { id: 'zh-ja', base: ZH_PROFILE, target: JA_PROFILE };
const JA_EN = { id: 'ja-en', base: JA_PROFILE, target: EN_PROFILE };
const ZH_EN = { id: 'zh-en', base: ZH_PROFILE, target: EN_PROFILE };
const KO_EN = { id: 'ko-en', base: KO_PROFILE, target: EN_PROFILE };

function mockJsonResponse(payload) {
  const raw = JSON.stringify(payload);
  return {
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    text: async () => raw,
    json: async () => payload,
  };
}

function createMockDoc() {
  const makeNode = (tagName) => ({
    tagName: String(tagName).toUpperCase(),
    nodeType: 1,
    className: '',
    dataset: {},
    attributes: {},
    childNodes: [],
    parentNode: null,
    ownerDocument: null,
    get textContent() {
      return this.childNodes.map((c) => c.textContent || '').join('');
    },
    set textContent(val) {
      this.childNodes = val
        ? [{ nodeType: 3, textContent: String(val), parentNode: this, ownerDocument: this.ownerDocument }]
        : [];
    },
    setAttribute(name, value) {
      this.attributes[name] = String(value);
      if (name === 'data-aid-base') this.dataset.aidBase = String(value);
    },
    appendChild(child) {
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
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    querySelectorAll(sel) {
      const target = String(sel).toUpperCase();
      const out = [];
      const walk = (n) => {
        for (const child of n.childNodes || []) {
          if (child.nodeType === 1) {
            if (
              child.tagName === target
              || (sel === '.w' && String(child.className).split(/\s+/).includes('w'))
              || (sel === '.en' && String(child.className).split(/\s+/).includes('en'))
            ) {
              out.push(child);
            }
            walk(child);
          }
        }
      };
      walk(this);
      return out;
    },
  });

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

describe('Role-partitioned base ruby hydration and script-mismatch guardrails', () => {
  const origFetch = globalThis.fetch;
  const origDocument = globalThis.document;

  beforeEach(() => {
    hydrateLanguage({
      active: 'ja-zh',
      pairs: [JA_ZH, ZH_JA, JA_EN, ZH_EN, KO_EN],
      profiles: [EN_PROFILE, JA_PROFILE, ZH_PROFILE, KO_PROFILE],
    });
    invalidateGlossary();
  });

  afterEach(() => {
    invalidateGlossary();
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
  });

  it('isolates base_entries from target entries and global glossary in glossary-cache.js and clears both on invalidateGlossary', async () => {
    globalThis.fetch = async (url) => {
      if (String(url) === '/api/glossary') {
        return mockJsonResponse({
          entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan (zh global)', reading: 'rìběn' }],
          },
        });
      }
      if (String(url) === '/api/glossary/article/ja-zh-lesson') {
        return mockJsonResponse({
          slug: 'ja-zh-lesson',
          entries: {
            'w:市場': [{ term: '市場', gloss: 'market (zh)', reading: 'shìchǎng' }],
          },
          base_entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan (ja)', reading: 'にほん' }],
            'w:市場': [{ term: '市場', gloss: 'market (ja)', reading: 'いちば' }],
          },
          count: 1,
          ipa: {},
        });
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    };

    await ensureGlossary('ja-zh-lesson');

    // Target lookups read global glossary then target article lexicon as before
    assert.equal(localEntry('日本', 'ja-zh-lesson', { pair: JA_ZH })?.reading, 'rìběn');
    assert.equal(localEntry('市場', 'ja-zh-lesson', { pair: JA_ZH })?.reading, 'shìchǎng');

    // Base lookups read ONLY from base_entries, never global glossary or target article lexicon
    assert.equal(localEntry('日本', 'ja-zh-lesson', { pair: ZH_JA, role: 'base' })?.reading, 'にほん');
    assert.equal(localEntry('市場', 'ja-zh-lesson', { pair: ZH_JA, role: 'base' })?.reading, 'いちば');

    // A token present only in target cache returns null for base role
    cacheLocalEntry('経済', { term: '経済', gloss: 'economy (zh)', reading: 'jīngjì' }, 'ja-zh-lesson', { pair: JA_ZH });
    assert.equal(localEntry('経済', 'ja-zh-lesson', { pair: ZH_JA, role: 'base' }), null);

    // invalidateGlossary clears both target and base caches
    invalidateGlossary();
    assert.equal(localEntry('日本', 'ja-zh-lesson', { pair: JA_ZH }), null);
    assert.equal(localEntry('日本', 'ja-zh-lesson', { pair: ZH_JA, role: 'base' }), null);
  });

  it('hydrates ja-zh base ruby with Japanese hiragana and never injects Chinese pinyin on shared Han characters', async () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    globalThis.fetch = async (url) => {
      if (String(url) === '/api/glossary') {
        return mockJsonResponse({
          entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'rìběn' }],
            'w:市場': [{ term: '市場', gloss: 'market', reading: 'shìchǎng' }],
            'w:経済': [{ term: '経済', gloss: 'economy', reading: 'jīngjì' }],
          },
        });
      }
      if (String(url) === '/api/glossary/article/ja-zh-shared') {
        return mockJsonResponse({
          slug: 'ja-zh-shared',
          entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'rìběn' }],
            'w:市場': [{ term: '市場', gloss: 'market', reading: 'shìchǎng' }],
            'w:経済': [{ term: '経済', gloss: 'economy', reading: 'jīngjì' }],
          },
          base_entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'にほん' }],
            'w:市場': [{ term: '市場', gloss: 'market', reading: 'いちば' }],
            'w:経済': [{ term: '経済', gloss: 'economy', reading: 'けいざい' }],
          },
          count: 3,
          ipa: {},
        });
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    };

    await ensureGlossary('ja-zh-shared');

    const prose = doc.createElement('div');
    const baseSpan = doc.createElement('bdi');
    baseSpan.className = 'en';
    baseSpan.appendChild(doc.createTextNode('日本 市場 経済'));
    const targetWord = doc.createElement('span');
    targetWord.className = 'w';
    targetWord.dataset.word = '日本';
    targetWord.textContent = '日本';
    prose.appendChild(baseSpan);
    prose.appendChild(targetWord);

    const count = hydrateInlineRubyAidsForState(
      'ja-zh-shared',
      { article: { slug: 'ja-zh-shared' }, pair: JA_ZH },
      { pair: JA_ZH, prose, createRubyElement },
    );

    assert.equal(count, 4);
    const baseRubies = baseSpan.querySelectorAll('ruby');
    assert.deepEqual(
      baseRubies.map((r) => [r.className, r.dataset.aidBase, r.childNodes[2].textContent]),
      [
        ['aid-furigana', '日本', 'にほん'],
        ['aid-furigana', '市場', 'いちば'],
        ['aid-furigana', '経済', 'けいざい'],
      ],
    );
    const targetRuby = targetWord.querySelector('ruby');
    assert.equal(targetRuby.className, 'aid-pinyin');
    assert.equal(targetRuby.childNodes[2].textContent, 'rìběn');
  });

  it('hydrates zh-ja base ruby with Chinese pinyin and never injects Japanese hiragana on shared Han characters', async () => {
    const doc = createMockDoc();
    globalThis.document = doc;
    hydrateLanguage({
      active: 'zh-ja',
      pairs: [JA_ZH, ZH_JA, JA_EN, ZH_EN, KO_EN],
      profiles: [EN_PROFILE, JA_PROFILE, ZH_PROFILE, KO_PROFILE],
    });

    globalThis.fetch = async (url) => {
      if (String(url) === '/api/glossary') {
        return mockJsonResponse({
          entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'にほん' }],
            'w:市場': [{ term: '市場', gloss: 'market', reading: 'いちば' }],
          },
        });
      }
      if (String(url) === '/api/glossary/article/zh-ja-shared') {
        return mockJsonResponse({
          slug: 'zh-ja-shared',
          entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'にほん' }],
            'w:市場': [{ term: '市場', gloss: 'market', reading: 'いちば' }],
          },
          base_entries: {
            'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'rìběn' }],
            'w:市場': [{ term: '市場', gloss: 'market', reading: 'shìchǎng' }],
          },
          count: 2,
          ipa: {},
        });
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    };

    await ensureGlossary('zh-ja-shared');

    const prose = doc.createElement('div');
    const baseSpan = doc.createElement('bdi');
    baseSpan.className = 'en';
    baseSpan.appendChild(doc.createTextNode('日本 市場'));
    prose.appendChild(baseSpan);

    const count = hydrateInlineRubyAidsForState(
      'zh-ja-shared',
      { article: { slug: 'zh-ja-shared' }, pair: ZH_JA },
      { pair: ZH_JA, prose, createRubyElement },
    );

    assert.equal(count, 2);
    const baseRubies = baseSpan.querySelectorAll('ruby');
    assert.deepEqual(
      baseRubies.map((r) => [r.className, r.dataset.aidBase, r.childNodes[2].textContent]),
      [
        ['aid-pinyin', '日本', 'rìběn'],
        ['aid-pinyin', '市場', 'shìchǎng'],
      ],
    );
  });

  it('hydrates covered base tokens on ja-en, zh-en, and ko-en from preloaded base_entries', async () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/glossary/article/ja-en-1')) {
        return mockJsonResponse({
          slug: 'ja-en-1',
          entries: {},
          base_entries: { 'w:日本': [{ term: '日本', gloss: 'Japan', reading: 'にほん' }] },
          count: 0,
          ipa: {},
        });
      }
      if (String(url).includes('/api/glossary/article/zh-en-1')) {
        return mockJsonResponse({
          slug: 'zh-en-1',
          entries: {},
          base_entries: { 'w:市场': [{ term: '市场', gloss: 'market', reading: 'shìchǎng' }] },
          count: 0,
          ipa: {},
        });
      }
      if (String(url).includes('/api/glossary/article/ko-en-1')) {
        return mockJsonResponse({
          slug: 'ko-en-1',
          entries: {},
          base_entries: { 'w:경제': [{ term: '경제', gloss: 'economy', hanja: '經濟' }] },
          count: 0,
          ipa: {},
        });
      }
      return mockJsonResponse({ entries: {} });
    };

    await preloadArticleGlossary('ja-en-1');
    await preloadArticleGlossary('zh-en-1');
    await preloadArticleGlossary('ko-en-1');

    const cases = [
      { slug: 'ja-en-1', pair: JA_EN, text: '日本', cls: 'aid-furigana', expected: 'にほん' },
      { slug: 'zh-en-1', pair: ZH_EN, text: '市场', cls: 'aid-pinyin', expected: 'shìchǎng' },
      { slug: 'ko-en-1', pair: KO_EN, text: '경제', cls: 'aid-hanja', expected: '經濟' },
    ];
    for (const c of cases) {
      const prose = doc.createElement('div');
      const baseSpan = doc.createElement('bdi');
      baseSpan.className = 'en';
      baseSpan.appendChild(doc.createTextNode(c.text));
      prose.appendChild(baseSpan);
      const count = hydrateInlineRubyAidsForState(
        c.slug,
        { article: { slug: c.slug }, pair: c.pair },
        { pair: c.pair, prose, createRubyElement },
      );
      assert.equal(count, 1, `Expected base hydration on ${c.pair.id}`);
      const ruby = baseSpan.querySelector('ruby');
      assert.equal(ruby.className, c.cls);
      assert.equal(ruby.childNodes[2].textContent, c.expected);
    }
  });

  it('extractAidText rejects script-mismatched readings as defense in depth', () => {
    const furiganaAid = JA_PROFILE.reading_aids[0];
    const pinyinAid = ZH_PROFILE.reading_aids[0];
    const hanjaAid = KO_PROFILE.reading_aids[0];

    // Valid scripts pass
    assert.equal(extractAidText({ reading: 'にほん' }, furiganaAid, '日本'), 'にほん');
    assert.equal(extractAidText({ reading: 'rìběn' }, pinyinAid, '日本'), 'rìběn');
    assert.equal(extractAidText({ hanja: '經濟' }, hanjaAid, '경제'), '經濟');

    // Mismatched scripts are rejected
    assert.equal(extractAidText({ reading: 'rìběn' }, furiganaAid, '日本'), null);
    assert.equal(extractAidText({ reading: 'にほん' }, pinyinAid, '日本'), null);
    assert.equal(extractAidText({ hanja: 'WRONG_LATIN' }, hanjaAid, '경제'), null);
    assert.equal(extractAidText({ hanja: 'けいざい' }, hanjaAid, '경제'), null);

    // Also works when aid is passed as a bare id string
    assert.equal(extractAidText({ reading: 'shìchǎng' }, 'furigana', '市場'), null);
    assert.equal(extractAidText({ reading: 'いちば' }, 'pinyin', '市場'), null);

    // lookupHydrationAid also rejects corrupted base cache entry via extractAidText
    cacheLocalEntry('日本', { term: '日本', reading: 'rìběn' }, 'corrupt-slug', { pair: ZH_JA, role: 'base' });
    assert.equal(
      lookupHydrationAid('日本', { ...furiganaAid, role: 'base', lang: 'ja' }, 'corrupt-slug', { pair: ZH_JA, role: 'base' }),
      null,
    );
  });
});
