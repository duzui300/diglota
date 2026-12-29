import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { foldForCompare, hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  ensureGlossary,
  invalidateGlossary,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import { createRubyElement } from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import {
  hydrateInlineRubyAidsForState,
  splitTrailingOkurigana,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';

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
    {
      id: 'furigana', kind: 'ruby', label: 'Furigana', default_mode: 'adaptive', modes: ['adaptive', 'all', 'off'],
      lang: 'ja', role: 'target', card_field: 'reading',
      hydrate_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf\\u3005]', split_trailing_okurigana: true,
      aid_script_pattern: '[\\u3040-\\u309f\\u30a0-\\u30ff]',
    },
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
    {
      id: 'hanja', kind: 'ruby', label: 'Hanja', default_mode: 'off', modes: ['adaptive', 'all', 'off'],
      lang: 'ko', role: 'target', card_field: 'hanja', card_lang: 'zh-Hant',
      hydrate_script_pattern: '[\\uac00-\\ud7af]', aid_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
      base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
    },
  ],
};

const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE, reading_aids: JA_PROFILE.reading_aids };
const EN_KO = { id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE, reading_aids: KO_PROFILE.reading_aids };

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
  return {
    createTextNode(text) {
      return { nodeType: 3, textContent: String(text) };
    },
    createElement(tag) {
      return {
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
    },
  };
}

function makeWordNode(doc, word) {
  const node = doc.createElement('span');
  node.className = 'w';
  node.dataset = { word };
  node.ownerDocument = doc;
  node.textContent = word;
  return node;
}

describe('Surface-guarded inline ruby hydration and Japanese okurigana trimming', () => {
  const origDocument = globalThis.document;
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    hydrateLanguage({
      active: 'en-ja',
      pairs: [EN_JA, EN_KO],
      profiles: [EN_PROFILE, JA_PROFILE, KO_PROFILE],
    });
    invalidateGlossary();
  });

  afterEach(() => {
    invalidateGlossary();
    if (origDocument === undefined) delete globalThis.document;
    else globalThis.document = origDocument;
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
  });

  it('splitTrailingOkurigana separates shared trailing kana while keeping kanji base and reading non-empty', () => {
    assert.deepEqual(splitTrailingOkurigana('食べる', 'たべる'), {
      rubyBase: '食',
      rubyAid: 'た',
      trailingKana: 'べる',
    });
    assert.deepEqual(splitTrailingOkurigana('明確な', 'めいかくな'), {
      rubyBase: '明確',
      rubyAid: 'めいかく',
      trailingKana: 'な',
    });
    assert.deepEqual(splitTrailingOkurigana('大きい', 'おおきい'), {
      rubyBase: '大',
      rubyAid: 'おお',
      trailingKana: 'きい',
    });
    assert.deepEqual(splitTrailingOkurigana('小さな', 'ちいさな'), {
      rubyBase: '小',
      rubyAid: 'ちい',
      trailingKana: 'さな',
    });
    assert.deepEqual(splitTrailingOkurigana('見る', 'みる'), {
      rubyBase: '見',
      rubyAid: 'み',
      trailingKana: 'る',
    });
    assert.deepEqual(splitTrailingOkurigana('図書館', 'としょかん'), {
      rubyBase: '図書館',
      rubyAid: 'としょかん',
      trailingKana: '',
    });
  });

  it('hydrateInlineRubyAidsForState skips non-exact JA stem hits and trims okurigana on exact hits', async () => {
    const doc = createMockDoc();
    globalThis.document = doc;
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/glossary/article/ja-test')) {
        return mockJsonResponse({
          language_pair: 'en-ja',
          entries: {
            [`w:${foldForCompare('食べた', EN_JA)}`]: [{ term: '食べ物', gloss: 'food', reading: 'たべもの', source: 'lexicon' }],
            [`w:${foldForCompare('食べる', EN_JA)}`]: [{ term: '食べる', gloss: 'to eat', reading: 'たべる', source: 'lexicon' }],
            [`w:${foldForCompare('図書館', EN_JA)}`]: [{ term: '図書館', gloss: 'library', reading: 'としょかん', source: 'lexicon' }],
          },
        });
      }
      return mockJsonResponse({ entries: {} });
    };

    await ensureGlossary('ja-test');

    const inflectedNode = makeWordNode(doc, '食べた');
    const okuriganaNode = makeWordNode(doc, '食べる');
    const kanjiOnlyNode = makeWordNode(doc, '図書館');
    const prose = {
      ownerDocument: doc,
      querySelectorAll(sel) {
        return sel === '.w' ? [inflectedNode, okuriganaNode, kanjiOnlyNode] : [];
      },
    };

    const hydrated = hydrateInlineRubyAidsForState(
      'ja-test',
      { article: { slug: 'ja-test' }, pair: EN_JA },
      { pair: EN_JA, prose, createRubyElement },
    );

    assert.equal(hydrated, 2);

    // Non-exact stem hit (食べた -> 食べ物) must NOT receive mismatched furigana.
    assert.equal(inflectedNode.querySelector('ruby'), null);
    assert.equal(inflectedNode.textContent, '食べた');

    // Exact hit with okurigana (食べる) wraps only 食 in <ruby> and appends べる as plain text.
    const eatRuby = okuriganaNode.querySelector('ruby');
    assert.ok(eatRuby);
    assert.equal(eatRuby.className, 'aid-furigana');
    assert.equal(eatRuby.childNodes[0].textContent, '食');
    assert.equal(eatRuby.childNodes[2].textContent, 'た');
    assert.equal(okuriganaNode.childNodes.length, 2);
    assert.equal(okuriganaNode.childNodes[1].nodeType, 3);
    assert.equal(okuriganaNode.childNodes[1].textContent, 'べる');
    assert.equal(okuriganaNode.dataset.word, '食べる');

    // Kanji-only exact hit (図書館) has no trailing text node.
    const libRuby = kanjiOnlyNode.querySelector('ruby');
    assert.ok(libRuby);
    assert.equal(libRuby.childNodes[0].textContent, '図書館');
    assert.equal(libRuby.childNodes[2].textContent, 'としょかん');
    assert.equal(kanjiOnlyNode.childNodes.length, 1);
  });

  it('hydrateInlineRubyAidsForState skips non-exact KO particle hits while hydrating exact KO hanja', async () => {
    hydrateLanguage({
      active: 'en-ko',
      pairs: [EN_JA, EN_KO],
      profiles: [EN_PROFILE, JA_PROFILE, KO_PROFILE],
    });
    const doc = createMockDoc();
    globalThis.document = doc;
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/glossary/article/ko-test')) {
        return mockJsonResponse({
          language_pair: 'en-ko',
          entries: {
            [`w:${foldForCompare('시간이', EN_KO)}`]: [{ term: '시간', gloss: 'time', hanja: '時間', source: 'lexicon' }],
            [`w:${foldForCompare('시간', EN_KO)}`]: [{ term: '시간', gloss: 'time', hanja: '時間', source: 'lexicon' }],
          },
        });
      }
      return mockJsonResponse({ entries: {} });
    };

    await ensureGlossary('ko-test');

    const particleNode = makeWordNode(doc, '시간이');
    const exactNode = makeWordNode(doc, '시간');
    const prose = {
      ownerDocument: doc,
      querySelectorAll(sel) {
        return sel === '.w' ? [particleNode, exactNode] : [];
      },
    };

    const hydrated = hydrateInlineRubyAidsForState(
      'ko-test',
      { article: { slug: 'ko-test' }, pair: EN_KO },
      { pair: EN_KO, prose, createRubyElement },
    );

    assert.equal(hydrated, 1);
    assert.equal(particleNode.querySelector('ruby'), null);
    assert.equal(particleNode.textContent, '시간이');
    const exactRuby = exactNode.querySelector('ruby');
    assert.ok(exactRuby);
    assert.equal(exactRuby.className, 'aid-hanja');
    assert.equal(exactRuby.childNodes[0].textContent, '시간');
    assert.equal(exactRuby.childNodes[2].textContent, '時間');
  });
});
