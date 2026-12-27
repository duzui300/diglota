import assert from 'node:assert/strict';
import fs from 'node:fs';
import { describe, it } from 'node:test';

import { cacheLocalEntry } from '../../packages/ui/static/js/lib/glossary-cache.js';
import { setLanguagePair } from '../../packages/ui/static/js/lib/language.js';
import { mdBlock, mdInline, resolveReadingAidKind, resolveRubyAidKind } from '../../packages/ui/static/js/lib/markdown.js';
import { cardRowHtml, deckAidChipsHtml } from '../../packages/ui/static/js/views/cards.js';
import {
  articleSections,
  createRubyElement,
  renderBlock,
  renderRail,
  renderToc,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import { hydrateInlineRubyAidsForState } from '../../packages/ui/static/js/views/reader/vocab-actions.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [
    { id: 'ipa', kind: 'phonetic', label: 'IPA', default_mode: 'off', applies_to: 'target', modes: ['off', 'on'] },
  ],
};

const JA_PROFILE = {
  code: 'ja',
  name: 'Japanese',
  script: 'kana',
  direction: 'ltr',
  word_spaced: false,
  reading_aids: [
    { id: 'furigana', kind: 'ruby', label: 'Furigana', default_mode: 'all', applies_to: 'both', modes: ['off', 'adaptive', 'all'] },
  ],
};

const ZH_PROFILE = {
  code: 'zh',
  name: 'Chinese',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  reading_aids: [
    { id: 'pinyin', kind: 'ruby', label: 'Pinyin', default_mode: 'all', applies_to: 'both', modes: ['off', 'adaptive', 'all'] },
  ],
};

const KO_PROFILE = {
  code: 'ko',
  name: 'Korean',
  script: 'hangul',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [
    { id: 'hanja', kind: 'ruby', label: 'Hanja', default_mode: 'adaptive', applies_to: 'both', modes: ['off', 'adaptive', 'all'] },
  ],
};

const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE };
const EN_ZH = { id: 'en-zh', base: EN_PROFILE, target: ZH_PROFILE };
const EN_KO = { id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE };
const JA_EN = { id: 'ja-en', base: JA_PROFILE, target: EN_PROFILE };
const JA_ZH = { id: 'ja-zh', base: JA_PROFILE, target: ZH_PROFILE };
const KO_JA = { id: 'ko-ja', base: KO_PROFILE, target: JA_PROFILE };

function createMockDoc() {
  const makeNode = (tagName) => {
    const node = {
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
        const all = this.querySelectorAll(sel);
        return all[0] || null;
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
    };
    return node;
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

describe('Unified reading-aid toggles, heading annotations, and base-language hydration', () => {
  it('mdInline and mdBlock emit classed ruby tags for single-aid and composed multi-aid pairs', () => {
    assert.equal(resolveRubyAidKind('市場', 'いちば', EN_JA), 'furigana');
    assert.equal(resolveRubyAidKind('市场', 'shìchǎng', EN_ZH), 'pinyin');
    assert.equal(resolveRubyAidKind('경제', '經濟', EN_KO), 'hanja');

    // Composed ja-zh pair resolves furigana vs pinyin by aid script
    const jaZh = mdInline('{市場|いちば}と{市场|shìchǎng}', JA_ZH);
    assert.ok(jaZh.includes('<ruby class="aid-furigana">市場<rp>(</rp><rt class="reading-aid">いちば</rt><rp>)</rp></ruby>'));
    assert.ok(jaZh.includes('<ruby class="aid-pinyin">市场<rp>(</rp><rt class="reading-aid">shìchǎng</rt><rp>)</rp></ruby>'));

    // Composed ko-ja pair resolves hanja vs furigana by script
    const koJa = mdBlock('- {경제|經濟} and {市場|いちば}', KO_JA);
    assert.ok(koJa.includes('<ruby class="aid-hanja">경제<rp>(</rp><rt class="reading-aid">經濟</rt><rp>)</rp></ruby>'));
    assert.ok(koJa.includes('<ruby class="aid-furigana">市場<rp>(</rp><rt class="reading-aid">いちば</rt><rp>)</rp></ruby>'));

    // Explicit aidKind option overrides resolution
    assert.ok(mdInline('{word|aid}', { aidKind: 'pinyin' }).includes('<ruby class="aid-pinyin">'));
    assert.equal(resolveReadingAidKind('shìchǎng', EN_ZH), 'pinyin');
    assert.equal(resolveReadingAidKind('いちば', EN_JA), 'furigana');
  });

  it('renderBlock preserves ruby annotations and .w target wrappers in headings, bylines, dates, and refs while TOC stays plain text', () => {
    const blocks = [
      {
        kind: 'h',
        level: 2,
        spans: [
          { lang: 'en', text: 'At the ' },
          { lang: 'ja', text: '市場', annotations: [{ start: 0, end: 2, aid: 'いちば' }] },
        ],
      },
      {
        kind: 'byline',
        spans: [{ lang: 'ja', text: '山田', annotations: [{ start: 0, end: 2, aid: 'やまだ' }] }],
      },
      {
        kind: 'date',
        spans: [{ lang: 'ja', text: '三月', annotations: [{ start: 0, end: 2, aid: 'さんがつ' }] }],
      },
      {
        kind: 'ref',
        spans: [{ lang: 'ja', text: '出典', annotations: [{ start: 0, end: 2, aid: 'しゅってん' }] }],
      },
      {
        kind: 'h',
        level: 2,
        spans: [{ lang: 'en', text: 'Second Section' }],
      },
    ];

    const hHtml = renderBlock(blocks[0], 0, null, new Set(), EN_JA);
    assert.ok(hHtml.startsWith('<h2 id="sec-0" data-block="0" tabindex="-1">'));
    assert.ok(hHtml.includes('<ruby class="aid-furigana">市場<rp>(</rp><rt class="reading-aid">いちば</rt><rp>)</rp></ruby>'));
    assert.ok(hHtml.includes('class="w" data-word="市場"'));
    assert.equal(hHtml.includes('sent-play'), false);

    const bylineHtml = renderBlock(blocks[1], 1, null, new Set(), EN_JA);
    assert.ok(bylineHtml.includes('<ruby class="aid-furigana">山田'));
    assert.equal(bylineHtml.includes('sent-play'), false);

    const dateHtml = renderBlock(blocks[2], 2, null, new Set(), EN_JA);
    assert.ok(dateHtml.includes('<ruby class="aid-furigana">三月'));

    const refHtml = renderBlock(blocks[3], 3, null, new Set(), EN_JA);
    assert.ok(refHtml.includes('<ruby class="aid-furigana">出典'));

    const article = { slug: 'ja-headings', blocks };
    const sections = articleSections(article);
    assert.deepEqual(sections.map((s) => s.text), ['At the 市場', 'Second Section']);
    const tocHtml = renderToc(article);
    assert.ok(tocHtml.includes('At the 市場'));
    assert.equal(tocHtml.includes('<ruby'), false);
  });

  it('rail, Saved Words, and style.css expose unified aid-kind and IPA toggle classes', () => {
    const railHtml = renderRail(
      {
        slug: 'zh-demo',
        blocks: [],
        focus: [{ es: '市场', en: 'market', reading: 'shìchǎng', ipa: '/ʂɻ̩˥˩tʂʰɑŋ˨˩˦/' }],
        vocab: [
          {
            term: '茶馆',
            gloss: 'teahouse',
            reading: 'cháguǎn',
            ipa: '/tʂʰa˧˥kwan˨˩˦/',
            examples: ['我在{茶馆|cháguǎn}喝茶。'],
          },
        ],
        grammar: [
          { title: 'Using {茶馆|cháguǎn}', example: '{茶馆|cháguǎn}很安静。', explanation: 'Note on {市场|shìchǎng}.' },
        ],
      },
      EN_ZH,
    );
    assert.ok(railHtml.includes('class="reading-aid vocab-reading aid-pinyin"'));
    assert.ok(railHtml.includes('class="ipa-cue vocab-ipa aid-ipa"'));
    assert.ok(railHtml.includes('<ruby class="aid-pinyin">茶馆<rp>(</rp><rt class="reading-aid">cháguǎn</rt><rp>)</rp></ruby>'));
    assert.ok(railHtml.includes('<ruby class="aid-pinyin">市场<rp>(</rp><rt class="reading-aid">shìchǎng</rt><rp>)</rp></ruby>'));

    setLanguagePair(EN_JA);
    const chipsHtml = deckAidChipsHtml({ reading: 'としょかん', hanja: '圖書館', ipa: '/toɕokaɴ/' }, EN_JA);
    assert.ok(chipsHtml.includes('class="deck-aid aid-furigana"'));
    assert.ok(chipsHtml.includes('class="deck-aid aid-hanja"'));
    assert.ok(chipsHtml.includes('class="deck-aid deck-aid-ipa aid-ipa"'));

    const rowHtml = cardRowHtml({ id: 7, term: '図書館', reading: 'としょかん', ipa: '/toɕokaɴ/', gloss: 'library', stage: 'new' });
    assert.ok(rowHtml.includes('class="deck-aid aid-furigana"'));
    assert.ok(rowHtml.includes('class="deck-aid deck-aid-ipa aid-ipa"'));

    const css = fs.readFileSync(new URL('../../packages/ui/static/style.css', import.meta.url), 'utf8');
    for (const kind of ['furigana', 'pinyin', 'hanja']) {
      assert.ok(css.includes(`body.aid-${kind}-off ruby.aid-${kind} rt`), `missing ruby off rule for ${kind}`);
      assert.ok(css.includes(`body.aid-${kind}-off .reading-aid.aid-${kind}`), `missing rail off rule for ${kind}`);
      assert.ok(css.includes(`body.aid-${kind}-off .popover-aid.aid-${kind}`), `missing popover off rule for ${kind}`);
      assert.ok(css.includes(`body.aid-${kind}-off .deck-aid.aid-${kind}`), `missing deck off rule for ${kind}`);
    }
    assert.ok(css.includes('body.aid-ipa-on .ipa-cue'));
    assert.ok(css.includes('body.aid-ipa-on .deck-aid.aid-ipa'));
    assert.ok(css.includes('body.aid-ipa-on .popover-aid.aid-ipa'));
  });

  it('hydrateInlineRubyAidsForState hydrates base-language CJK spans on ja-en, ja-zh, and ko-ja without .w wrappers', () => {
    const doc = createMockDoc();
    globalThis.document = doc;

    // 1. ja-en: target is English (no target ruby aid), base is Japanese (furigana applies_to="both")
    setLanguagePair(JA_EN);
    const proseJaEn = doc.createElement('div');
    const enBaseSpan = doc.createElement('bdi');
    enBaseSpan.className = 'en';
    enBaseSpan.appendChild(doc.createTextNode('図書館で'));
    // Pre-existing server ruby inside .en must never be duplicated
    const existingRuby = createRubyElement('時間', 'EXISTING', 'furigana', doc);
    enBaseSpan.appendChild(existingRuby);
    enBaseSpan.appendChild(doc.createTextNode('を食べる。'));
    proseJaEn.appendChild(enBaseSpan);

    cacheLocalEntry('図書館', { term: '図書館', gloss: 'library', reading: 'としょかん' }, 'ja-en-story', {
      pair: 'ja-en',
      activePair: 'ja-en',
    });
    cacheLocalEntry('時間', { term: '時間', gloss: 'time', reading: 'じかん' }, 'ja-en-story', {
      pair: 'ja-en',
      activePair: 'ja-en',
    });
    cacheLocalEntry('食べる', { term: '食べる', gloss: 'eat', reading: 'たべる' }, 'ja-en-story', {
      pair: 'ja-en',
      activePair: 'ja-en',
    });

    let synced = 0;
    const countJaEn = hydrateInlineRubyAidsForState(
      'ja-en-story',
      { article: { slug: 'ja-en-story' }, pair: JA_EN },
      {
        pair: JA_EN,
        prose: proseJaEn,
        createRubyElement,
        onSyncAdaptiveRuby: () => { synced += 1; },
      },
    );

    assert.equal(countJaEn, 2);
    assert.equal(synced, 1);
    assert.equal(enBaseSpan.querySelectorAll('.w').length, 0);
    const rubies = enBaseSpan.querySelectorAll('ruby');
    assert.equal(rubies.length, 3);
    assert.equal(rubies[0].className, 'aid-furigana');
    assert.equal(rubies[0].dataset.aidBase, '図書館');
    assert.equal(rubies[0].childNodes[2].textContent, 'としょかん');
    // Existing server ruby preserved untouched
    assert.equal(rubies[1].childNodes[2].textContent, 'EXISTING');
    // Okurigana trimmed on base-language Japanese verb
    assert.equal(rubies[2].dataset.aidBase, '食');
    assert.equal(rubies[2].childNodes[2].textContent, 'た');

    // 2. ja-zh: BOTH target zh (pinyin) and base ja (furigana) hydrate in one pass
    setLanguagePair(JA_ZH);
    const proseJaZh = doc.createElement('div');
    const zhWord = doc.createElement('span');
    zhWord.className = 'w';
    zhWord.dataset.word = '图书馆';
    zhWord.textContent = '图书馆';
    const jaBase = doc.createElement('bdi');
    jaBase.className = 'en';
    jaBase.appendChild(doc.createTextNode('図書館へ行く'));
    proseJaZh.appendChild(zhWord);
    proseJaZh.appendChild(jaBase);

    cacheLocalEntry('图书馆', { term: '图书馆', gloss: 'library', reading: 'túshūguǎn' }, 'ja-zh-story', {
      pair: 'ja-zh',
      activePair: 'ja-zh',
    });
    cacheLocalEntry('図書館', { term: '図書館', gloss: 'library', reading: 'としょかん' }, 'ja-zh-story', {
      pair: 'ja-zh',
      activePair: 'ja-zh',
    });

    const countJaZh = hydrateInlineRubyAidsForState(
      'ja-zh-story',
      { article: { slug: 'ja-zh-story' }, pair: JA_ZH },
      { pair: JA_ZH, prose: proseJaZh, createRubyElement },
    );
    assert.equal(countJaZh, 2);
    assert.equal(zhWord.querySelector('ruby').className, 'aid-pinyin');
    assert.equal(jaBase.querySelector('ruby').className, 'aid-furigana');
    assert.equal(jaBase.querySelector('ruby').dataset.aidBase, '図書館');

    // 3. ko-ja: base Korean hanja hydrates inside .en without .w wrappers
    setLanguagePair(KO_JA);
    const proseKoJa = doc.createElement('div');
    const koBase = doc.createElement('bdi');
    koBase.className = 'en';
    koBase.appendChild(doc.createTextNode('도서관 앞에서 읽다'));
    proseKoJa.appendChild(koBase);

    cacheLocalEntry('도서관', { term: '도서관', gloss: 'library', hanja: '圖書館' }, 'ko-ja-story', {
      pair: 'ko-ja',
      activePair: 'ko-ja',
    });
    const countKoJa = hydrateInlineRubyAidsForState(
      'ko-ja-story',
      { article: { slug: 'ko-ja-story' }, pair: KO_JA },
      { pair: KO_JA, prose: proseKoJa, createRubyElement },
    );
    assert.equal(countKoJa, 1);
    assert.equal(koBase.querySelector('ruby').className, 'aid-hanja');
    assert.equal(koBase.querySelector('ruby').dataset.aidBase, '도서관');
    assert.equal(koBase.querySelector('ruby').childNodes[2].textContent, '圖書館');
    assert.equal(koBase.querySelectorAll('.w').length, 0);
  });
});
