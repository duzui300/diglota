import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { cacheLocalEntry, invalidateGlossary } from '../../packages/ui/static/js/lib/glossary-cache.js';
import {
  buildRubyHtml,
  createRubyElement,
  renderRail,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import { hydrateInlineRubyAidsForState } from '../../packages/ui/static/js/views/reader/vocab-actions.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['en-US'],
  tts_rate: 1.0,
  stopwords: ['the'],
  reading_aids: [],
};

const JA_PROFILE = {
  code: 'ja',
  name: 'Japanese',
  script: 'kana',
  direction: 'ltr',
  word_spaced: false,
  tts_locales: ['ja-JP'],
  tts_rate: 0.92,
  stopwords: [],
  reading_aids: [
    { id: 'furigana', kind: 'ruby', label: 'Furigana', default_mode: 'adaptive', modes: ['adaptive', 'all', 'off'], lang: 'ja', role: 'target' },
  ],
};

const ZH_PROFILE = {
  code: 'zh',
  name: 'Chinese',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  tts_locales: ['zh-CN'],
  tts_rate: 0.92,
  stopwords: [],
  reading_aids: [
    { id: 'pinyin', kind: 'ruby', label: 'Pinyin', default_mode: 'adaptive', modes: ['adaptive', 'all', 'off'], lang: 'zh', role: 'target' },
  ],
};

const KO_PROFILE = {
  code: 'ko',
  name: 'Korean',
  script: 'hangul',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['ko-KR'],
  tts_rate: 0.9,
  stopwords: [],
  reading_aids: [
    { id: 'hanja', kind: 'ruby', label: 'Hanja', default_mode: 'off', modes: ['adaptive', 'all', 'off'], lang: 'ko', role: 'target' },
  ],
};

const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE, reading_aids: JA_PROFILE.reading_aids };
const EN_ZH = { id: 'en-zh', base: EN_PROFILE, target: ZH_PROFILE, reading_aids: ZH_PROFILE.reading_aids };
const EN_KO = { id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE, reading_aids: KO_PROFILE.reading_aids };

function createMockDoc() {
  return {
    createTextNode(text) {
      return { nodeType: 3, textContent: String(text) };
    },
    createElement(tag) {
      const el = {
        tagName: tag.toUpperCase(),
        className: '',
        textContent: '',
        children: [],
        childNodes: [],
        appendChild(child) {
          this.childNodes.push(child);
          if (child.tagName) this.children.push(child);
          return child;
        },
        querySelector(sel) {
          const want = sel.toUpperCase();
          return this.children.find((c) => c.tagName === want) || null;
        },
      };
      return el;
    },
  };
}

function makeWordNode(doc, word, { existingRuby = false } = {}) {
  const node = doc.createElement('span');
  node.className = 'w';
  node.dataset = { word };
  node.ownerDocument = doc;
  if (existingRuby) {
    const ruby = createRubyElement(word, 'EXISTING', 'furigana', doc);
    node.appendChild(ruby);
  } else {
    node.textContent = word;
  }
  return node;
}

describe('Wave 23A CJK ruby builder, rail rendering, and client hydration', () => {
  const origDocument = globalThis.document;

  beforeEach(() => {
    hydrateLanguage({
      active: 'en-ja',
      pairs: [EN_JA, EN_ZH, EN_KO],
      profiles: [EN_PROFILE, JA_PROFILE, ZH_PROFILE, KO_PROFILE],
    });
    invalidateGlossary();
  });

  afterEach(() => {
    invalidateGlossary();
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
  });

  it('buildRubyHtml and createRubyElement produce consistent ruby markup', () => {
    const html = buildRubyHtml('図書館', 'としょかん', 'furigana');
    assert.equal(
      html,
      '<ruby class="aid-furigana">図書館<rp>(</rp><rt class="reading-aid">としょかん</rt><rp>)</rp></ruby>',
    );

    const doc = createMockDoc();
    const el = createRubyElement('図書館', 'としょかん', 'furigana', doc);
    assert.equal(el.tagName, 'RUBY');
    assert.equal(el.className, 'aid-furigana');
    assert.equal(el.childNodes.length, 4);
    assert.equal(el.childNodes[0].textContent, '図書館');
    assert.equal(el.childNodes[1].tagName, 'RP');
    assert.equal(el.childNodes[2].tagName, 'RT');
    assert.equal(el.childNodes[2].className, 'reading-aid');
    assert.equal(el.childNodes[2].textContent, 'としょかん');
    assert.equal(el.childNodes[3].tagName, 'RP');
  });

  it('renderRail displays VocabAnchor reading and hanja aids', () => {
    const html = renderRail(
      {
        slug: 'demo',
        blocks: [],
        focus: [],
        grammar: [],
        vocab: [
          { term: '図書館', gloss: 'library', reading: 'としょかん', examples: [] },
          { term: '시간', gloss: 'time', hanja: '時間', examples: [] },
        ],
      },
      EN_JA,
    );
    assert.match(html, /class="reading-aid vocab-reading aid-furigana" lang="ja" dir="ltr">\(としょかん\)<\/span>/);
    assert.match(html, /class="reading-aid vocab-hanja aid-hanja" lang="zh-Hant">\(時間\)<\/span>/);
  });

  it('hydrates furigana onto unannotated JA kanji words, skips kana-only and existing ruby, and syncs callbacks', () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    const kanjiWord = makeWordNode(doc, '図書館');
    const kanaWord = makeWordNode(doc, 'ゆっくり');
    const preAnnotatedWord = makeWordNode(doc, '時間', { existingRuby: true });
    const prose = {
      ownerDocument: doc,
      querySelectorAll(sel) {
        return sel === '.w' ? [kanjiWord, kanaWord, preAnnotatedWord] : [];
      },
    };

    cacheLocalEntry('図書館', { term: '図書館', gloss: 'library', reading: 'としょかん' }, 'ja-import', {
      pair: 'en-ja',
      activePair: 'en-ja',
    });
    cacheLocalEntry('ゆっくり', { term: 'ゆっくり', gloss: 'slowly', reading: 'ゆっくり' }, 'ja-import', {
      pair: 'en-ja',
      activePair: 'en-ja',
    });
    cacheLocalEntry('時間', { term: '時間', gloss: 'time', reading: 'じかん' }, 'ja-import', {
      pair: 'en-ja',
      activePair: 'en-ja',
    });

    let syncedProse = null;
    let invalidated = 0;
    const hydrated = hydrateInlineRubyAidsForState(
      'ja-import',
      { article: { slug: 'ja-import' }, pair: EN_JA },
      {
        pair: EN_JA,
        prose,
        createRubyElement,
        onSyncAdaptiveRuby: (p) => { syncedProse = p; },
        onInvalidateOffsets: () => { invalidated += 1; },
      },
    );

    assert.equal(hydrated, 1);
    assert.equal(syncedProse, prose);
    assert.equal(invalidated, 1);

    const injectedRuby = kanjiWord.querySelector('ruby');
    assert.ok(injectedRuby);
    assert.equal(injectedRuby.className, 'aid-furigana');
    assert.equal(injectedRuby.childNodes[2].textContent, 'としょかん');
    assert.equal(kanjiWord.dataset.word, '図書館');

    // Kana-only word must not be wrapped
    assert.equal(kanaWord.querySelector('ruby'), null);
    // Existing author ruby must remain untouched
    assert.equal(preAnnotatedWord.querySelector('ruby').childNodes[2].textContent, 'EXISTING');
  });

  it('hydrates pinyin for ZH and hanja for KO while respecting cross-pair isolation', () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    // Active pair is en-ja; opening a cross-pair en-ko article must not bleed global en-ja entries
    const koWord = makeWordNode(doc, '도서관');
    const koProse = {
      ownerDocument: doc,
      querySelectorAll(sel) {
        return sel === '.w' ? [koWord] : [];
      },
    };
    cacheLocalEntry('도서관', { term: '도서관', gloss: 'library', hanja: '圖書館' }, 'ko-import', {
      pair: 'en-ko',
      activePair: 'en-ja',
      skipGlobalGlossary: true,
    });
    const koCount = hydrateInlineRubyAidsForState(
      'ko-import',
      { article: { slug: 'ko-import' }, pair: EN_KO },
      { pair: EN_KO, prose: koProse, createRubyElement },
    );
    assert.equal(koCount, 1);
    assert.equal(koWord.querySelector('ruby').className, 'aid-hanja');
    assert.equal(koWord.querySelector('ruby').childNodes[2].textContent, '圖書館');

    const zhWord = makeWordNode(doc, '图书馆');
    const zhProse = {
      ownerDocument: doc,
      querySelectorAll(sel) {
        return sel === '.w' ? [zhWord] : [];
      },
    };
    cacheLocalEntry('图书馆', { term: '图书馆', gloss: 'library', reading: 'túshūguǎn' }, 'zh-import', {
      pair: 'en-zh',
      activePair: 'en-ja',
      skipGlobalGlossary: true,
    });
    const zhCount = hydrateInlineRubyAidsForState(
      'zh-import',
      { article: { slug: 'zh-import' }, pair: EN_ZH },
      { pair: EN_ZH, prose: zhProse, createRubyElement },
    );
    assert.equal(zhCount, 1);
    assert.equal(zhWord.querySelector('ruby').className, 'aid-pinyin');
    assert.equal(zhWord.querySelector('ruby').childNodes[2].textContent, 'túshūguǎn');
  });
});
