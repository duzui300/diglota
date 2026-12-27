import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  renderAnnotatedText,
  renderSentence,
  splitIntoRuns,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import {
  hydrateInlineIpaCuesForState,
  normalizeKnownStages,
  wordMastery,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';
import { createReaderKeydownHandler } from '../../packages/ui/static/js/views/reader/shortcuts.js';
import { extractSelectionBilingual } from '../../packages/ui/static/js/lib/bilingual-runs.js';
import { resolveSelectionTranslateTarget } from '../../packages/ui/static/js/components/selection-bar.js';
import { paintEntry } from '../../packages/ui/static/js/components/lookup-popover.js';
import {
  invalidateGlossary,
  localEntry,
  localIpa,
  preloadArticleGlossary,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import {
  currentReviewCard,
  currentReviewPhase,
  evaluateProduceAnswer,
  gradeCard,
  normalizeProduceAnswer,
  revealCard,
  undoLastReview,
  viewReview,
} from '../../packages/ui/static/js/views/review.js';
import { foldForCompare } from '../../packages/ui/static/js/lib/language.js';

const JA_PAIR = {
  id: 'en-ja',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  reading_aids: [{ id: 'furigana', kind: 'ruby', lang: 'ja', default_mode: 'adaptive' }],
  target: {
    code: 'ja',
    name: 'Japanese',
    script: 'kana',
    word_spaced: false,
    min_word_length: 1,
    min_stem_length: 2,
    stopwords: [],
    reading_aids: [{ id: 'furigana', kind: 'ruby', lang: 'ja', default_mode: 'adaptive' }],
  },
};

const KO_PAIR = {
  id: 'en-ko',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  reading_aids: [{ id: 'hanja', kind: 'ruby', lang: 'ko', default_mode: 'adaptive' }],
  target: {
    code: 'ko',
    name: 'Korean',
    script: 'hangul',
    word_spaced: true,
    min_word_length: 1,
    min_stem_length: 2,
    stopwords: [],
    reading_aids: [{ id: 'hanja', kind: 'ruby', lang: 'ko', default_mode: 'adaptive' }],
  },
};

const ZH_PAIR = {
  id: 'en-zh',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  reading_aids: [{ id: 'pinyin', kind: 'ruby', lang: 'zh', default_mode: 'adaptive' }],
  target: {
    code: 'zh',
    name: 'Chinese',
    script: 'cjk',
    word_spaced: false,
    min_word_length: 1,
    min_stem_length: 2,
    stopwords: [],
    reading_aids: [{ id: 'pinyin', kind: 'ruby', lang: 'zh', default_mode: 'adaptive' }],
  },
};

const ES_PAIR = {
  id: 'en-es',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, stopwords: ['the', 'and', 'to'], accent_chars: '' },
  reading_aids: [{ id: 'ipa', kind: 'inline', lang: 'es', default_mode: 'off' }],
  target: {
    code: 'es',
    name: 'Spanish',
    script: 'latin',
    word_spaced: true,
    min_word_length: 3,
    min_stem_length: 4,
    stopwords: ['el', 'la', 'de', 'que'],
    accent_chars: 'áéíóúüñ',
    reading_aids: [{ id: 'ipa', kind: 'inline', lang: 'es', default_mode: 'off' }],
  },
};

const FR_PAIR = {
  id: 'en-fr',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true, stopwords: ['the', 'and'], accent_chars: '' },
  target: {
    code: 'fr',
    name: 'French',
    script: 'latin',
    word_spaced: true,
    min_word_length: 3,
    min_stem_length: 4,
    stopwords: ['le', 'la', 'de'],
    accent_chars: 'àâæçéèêëîïôœùûüÿ',
    reading_aids: [{ id: 'ipa', kind: 'inline', lang: 'fr', default_mode: 'off' }],
  },
};

function extractDataWords(html) {
  return [...html.matchAll(/data-word="([^"]+)"/g)].map((m) => m[1]);
}

describe('Wave 22D-1: Whole-word ruby projection in prose-renderer', () => {
  it('keeps partial-word Japanese and Korean annotations inside one whole-word .w span', () => {
    const jaVerb = renderAnnotatedText('食べる', [{ start: 0, end: 1, aid: 'た' }], {
      isTarget: true, lang: 'ja', knownStages: null, savedSet: new Set(), pair: JA_PAIR,
    });
    assert.deepEqual(extractDataWords(jaVerb), ['食べる']);
    assert.ok(jaVerb.includes('<ruby class="aid-furigana">食<rp>(</rp><rt class="reading-aid">た</rt><rp>)</rp></ruby>べる'));

    const jaAdj = renderAnnotatedText('熱い', [{ start: 0, end: 1, aid: 'あつ' }], {
      isTarget: true, lang: 'ja', knownStages: null, savedSet: new Set(), pair: JA_PAIR,
    });
    assert.deepEqual(extractDataWords(jaAdj), ['熱い']);

    const koWord = renderAnnotatedText('안녕하세요', [{ start: 0, end: 2, aid: '安寧' }], {
      isTarget: true, lang: 'ko', knownStages: null, savedSet: new Set(), pair: KO_PAIR,
    });
    assert.deepEqual(extractDataWords(koWord), ['안녕하세요']);
    assert.ok(koWord.includes('<ruby class="aid-hanja">안녕<rp>(</rp><rt class="reading-aid">安寧</rt><rp>)</rp></ruby>하세요'));
  });

  it('keeps multi-annotation compounds and multi-token ruby phrases inside one .w span', () => {
    const compound = renderAnnotatedText('刻み込む', [
      { start: 0, end: 1, aid: 'きざ' },
      { start: 2, end: 3, aid: 'こ' },
    ], {
      isTarget: true, lang: 'ja', knownStages: null, savedSet: new Set(), pair: JA_PAIR,
    });
    assert.deepEqual(extractDataWords(compound), ['刻み込む']);
    assert.equal((compound.match(/<ruby /g) || []).length, 2);
    assert.ok(compound.includes('</ruby>み<ruby '));

    const jaPhrase = renderAnnotatedText('住宅街', [{ start: 0, end: 3, aid: 'じゅうたくがい' }], {
      isTarget: true, lang: 'ja', knownStages: null, savedSet: new Set(), pair: JA_PAIR,
    });
    assert.deepEqual(extractDataWords(jaPhrase), ['住宅街']);
    assert.equal((jaPhrase.match(/<ruby /g) || []).length, 1);

    const zhPhrase = renderAnnotatedText('这个星期', [{ start: 0, end: 4, aid: 'zhège xīngqī' }], {
      isTarget: true, lang: 'zh', knownStages: null, savedSet: new Set(), pair: ZH_PAIR,
    });
    assert.deepEqual(extractDataWords(zhPhrase), ['这个星期']);
    assert.equal((zhPhrase.match(/<ruby /g) || []).length, 1);
  });

  it('applies .stage-mature to whole-word annotated focus words and ignores malformed annotations', () => {
    const stages = normalizeKnownStages({ lemmas: { '食べる': 'mature', '刻み込む': 'mature' }, stems: {} });
    const html = renderAnnotatedText('食べる', [{ start: 0, end: 1, aid: 'た' }], {
      isTarget: true, lang: 'ja', knownStages: stages, savedSet: new Set(), pair: JA_PAIR,
    });
    assert.ok(html.includes('stage-mature'));
    assert.equal(wordMastery('食べる', stages, new Set(), JA_PAIR).stage, 'mature');

    const safe = renderAnnotatedText('食べる', [
      { start: 0, end: 1, aid: 'た' },
      { start: 0, end: 2, aid: 'overlap' },
      { start: 5, end: 2, aid: 'bad' },
      { start: 1, end: 2, aid: '   ' },
    ], {
      isTarget: true, lang: 'ja', knownStages: stages, savedSet: new Set(), pair: JA_PAIR,
    });
    assert.deepEqual(extractDataWords(safe), ['食べる']);
    assert.equal((safe.match(/<ruby /g) || []).length, 1);
  });

  it('reuses precomputedTokens for annotated target spans with a gloss in renderSentence', () => {
    const runs = splitIntoRuns([
      { lang: 'ja', text: '食べる', gloss: 'eat', annotations: [{ start: 0, end: 1, aid: 'た' }] },
    ], JA_PAIR);
    const stages = normalizeKnownStages({ lemmas: { '食べる': 'mature' }, stems: {} });
    const html = renderSentence(runs, stages, new Set(), JA_PAIR);
    assert.deepEqual(extractDataWords(html), ['食べる']);
    assert.ok(html.includes('gloss-known'));
    assert.ok(html.includes('stage-mature'));
  });
});

describe('Wave 22D-2: Preserve language spans in selection extraction and actions', () => {
  function makeMockNode({ nodeType = 1, classList = [], tagName = 'SPAN', textContent = '', children = [], parent = null } = {}) {
    const classes = new Set(classList);
    const node = {
      nodeType,
      tagName,
      textContent,
      childNodes: children,
      parentElement: parent,
      parentNode: parent,
      classList: {
        contains: (cls) => classes.has(cls),
      },
      closest(selector) {
        const selectors = selector.split(',').map((s) => s.trim()).filter(Boolean);
        let cur = this.nodeType === 1 ? this : this.parentElement;
        while (cur) {
          for (const sel of selectors) {
            if (sel.startsWith('.') && cur.classList?.contains(sel.slice(1))) return cur;
            if (!sel.startsWith('.') && String(cur.tagName || '').toLowerCase() === sel.toLowerCase()) return cur;
          }
          cur = cur.parentElement;
        }
        return null;
      },
    };
    for (const child of children) {
      child.parentElement = node;
      child.parentNode = node;
    }
    return node;
  }

  it('extracts target role for partial-node selection inside a single .es span', () => {
    const textNode = makeMockNode({ nodeType: 3, textContent: 'casa grande' });
    const wordSpan = makeMockNode({ classList: ['w'], children: [textNode] });
    makeMockNode({ classList: ['es'], tagName: 'BDI', children: [wordSpan] });

    const selection = {
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: textNode,
        startContainer: textNode,
        startOffset: 0,
        endContainer: textNode,
        endOffset: 4,
      }),
    };
    const res = extractSelectionBilingual(selection);
    assert.equal(res.text, 'casa');
    assert.deepEqual(res.runs, [{ role: 'target', text: 'casa' }]);
  });

  it('extracts ordered mixed .en/.es runs while skipping STRIP_AID_SELECTOR nodes', () => {
    const enText = makeMockNode({ nodeType: 3, textContent: 'I went to ' });
    const enSpan = makeMockNode({ classList: ['en'], tagName: 'BDI', children: [enText] });
    const esText = makeMockNode({ nodeType: 3, textContent: 'la casa' });
    const rtText = makeMockNode({ nodeType: 3, textContent: 'aid-reading' });
    const rtEl = makeMockNode({ tagName: 'RT', classList: ['reading-aid'], children: [rtText] });
    const ipaText = makeMockNode({ nodeType: 3, textContent: '/kasa/' });
    const ipaEl = makeMockNode({ classList: ['ipa-cue'], children: [ipaText] });
    const glossText = makeMockNode({ nodeType: 3, textContent: 'the house' });
    const glossEl = makeMockNode({ classList: ['gloss'], children: [glossText] });
    const esSpan = makeMockNode({ classList: ['es'], tagName: 'BDI', children: [esText, rtEl, ipaEl] });
    const sent = makeMockNode({ classList: ['sent'], children: [enSpan, esSpan, glossEl] });

    const selection = {
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: sent,
        startContainer: enText,
        startOffset: 0,
        endContainer: glossText,
        endOffset: glossText.textContent.length,
        intersectsNode: () => true,
      }),
    };

    const res = extractSelectionBilingual(selection);
    assert.equal(res.text, 'I went to la casa');
    assert.deepEqual(res.runs, [
      { role: 'base', text: 'I went to' },
      { role: 'target', text: 'la casa' },
    ]);
  });

  it('returns empty runs for non-span text and derives translation direction from runs', () => {
    const headingText = makeMockNode({ nodeType: 3, textContent: 'Chapter One' });
    makeMockNode({ tagName: 'H2', children: [headingText] });
    const res = extractSelectionBilingual({
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => ({
        collapsed: false,
        commonAncestorContainer: headingText,
        startContainer: headingText,
        startOffset: 0,
        endContainer: headingText,
        endOffset: 11,
      }),
    });
    assert.equal(res.text, 'Chapter One');
    assert.deepEqual(res.runs, []);

    assert.equal(
      resolveSelectionTranslateTarget('casa grande', [{ role: 'target', text: 'casa grande' }], ES_PAIR),
      'English',
    );
    assert.equal(
      resolveSelectionTranslateTarget('big house', [{ role: 'base', text: 'big house' }], ES_PAIR),
      'Spanish',
    );
    assert.equal(
      resolveSelectionTranslateTarget('big casa', [{ role: 'base', text: 'big' }, { role: 'target', text: 'casa' }], ES_PAIR),
      'English',
    );
    assert.equal(
      resolveSelectionTranslateTarget('hello world casa', [{ role: 'base', text: 'hello world' }, { role: 'target', text: 'casa' }], ES_PAIR),
      'Spanish',
    );
    assert.equal(
      resolveSelectionTranslateTarget('hola casa', [{ role: 'base', text: 'hola' }, { role: 'target', text: 'casa' }], ES_PAIR),
      'English',
    );
  });

  it('routes S reader shortcut to speakBilingualText when span runs exist and falls back to speak otherwise', () => {
    const calls = [];
    const handlerWithRuns = createReaderKeydownHandler({
      pair: ES_PAIR,
      prefs: { shortcutsEnabled: true },
      hasOpenOverlay: () => false,
      extractSelectionBilingual: () => ({
        text: 'casa grande',
        runs: [{ role: 'target', text: 'casa grande' }],
      }),
      speakBilingualText: (text, opts) => calls.push(['bilingual', text, opts]),
      speak: (text, opts) => calls.push(['speak', text, opts]),
    });
    handlerWithRuns({ key: 's', ctrlKey: false, metaKey: false, altKey: false, target: { tagName: 'DIV' } });
    assert.equal(calls.length, 1);
    assert.equal(calls[0][0], 'bilingual');
    assert.deepEqual(calls[0][2].runs, [{ role: 'target', text: 'casa grande' }]);

    const fallbackCalls = [];
    const handlerFallback = createReaderKeydownHandler({
      pair: ES_PAIR,
      prefs: { shortcutsEnabled: true },
      hasOpenOverlay: () => false,
      extractSelectionBilingual: () => ({ text: 'Chapter One', runs: [] }),
      speakBilingualText: (text, opts) => fallbackCalls.push(['bilingual', text, opts]),
      speak: (text, opts) => fallbackCalls.push(['speak', text, opts]),
    });
    handlerFallback({ key: 's', ctrlKey: false, metaKey: false, altKey: false, target: { tagName: 'DIV' } });
    assert.equal(fallbackCalls.length, 1);
    assert.equal(fallbackCalls[0][0], 'speak');
  });
});

describe('Wave 22D-3: Script-aware Produce review grading', () => {
  it('accepts toneless, spaced, tone-marked, and tone-numbered Chinese Pinyin readings', () => {
    const card = { term: '市场', lemma: '市场', reading: 'shìchǎng' };
    assert.equal(evaluateProduceAnswer('shichang', card, ZH_PAIR).kind, 'reading');
    assert.equal(evaluateProduceAnswer('shi chang', card, ZH_PAIR).kind, 'reading');
    assert.equal(evaluateProduceAnswer('shìchǎng', card, ZH_PAIR).kind, 'reading');
    assert.equal(evaluateProduceAnswer('shi4chang3', card, ZH_PAIR).kind, 'reading');
    assert.equal(evaluateProduceAnswer('市场', card, ZH_PAIR).kind, 'exact');
    assert.equal(evaluateProduceAnswer('shangchang', card, ZH_PAIR).kind, 'diff');
  });

  it('folds katakana to hiragana and ignores kana spacing while preserving dakuten voicing', () => {
    const card = { term: '市場', lemma: '市場', reading: 'いちば' };
    assert.equal(evaluateProduceAnswer('いちば', card, JA_PAIR).kind, 'reading');
    assert.equal(evaluateProduceAnswer('イチバ', card, JA_PAIR).kind, 'reading');
    assert.equal(evaluateProduceAnswer('いち ば', card, JA_PAIR).kind, 'reading');

    const voicedCard = { term: '画', lemma: '画', reading: 'が' };
    assert.equal(evaluateProduceAnswer('か', voicedCard, JA_PAIR).kind, 'diff');
    assert.equal(evaluateProduceAnswer('ガ', voicedCard, JA_PAIR).kind, 'reading');
  });

  it('normalizes typographic apostrophes for French contractions while preserving close/diff behavior', () => {
    assert.equal(normalizeProduceAnswer('l’eau'), "l'eau");
    assert.equal(normalizeProduceAnswer('l\u2018eau'), "l'eau");
    assert.equal(normalizeProduceAnswer('l\u02BCeau'), "l'eau");

    const apostropheCard = { term: 'l’eau', lemma: 'l’eau', reading: '' };
    assert.equal(evaluateProduceAnswer("l'eau", apostropheCard, FR_PAIR).kind, 'exact');
    assert.equal(evaluateProduceAnswer('le eau', apostropheCard, FR_PAIR).kind, 'diff');

    const accentCard = { term: 'café', lemma: 'café', reading: '' };
    assert.equal(evaluateProduceAnswer('cafe', accentCard, FR_PAIR).kind, 'close');
    assert.equal(evaluateProduceAnswer('café', accentCard, FR_PAIR).kind, 'exact');

    // foldForCompare remains unchanged for non-Latin scripts
    assert.equal(foldForCompare('shìchǎng', ZH_PAIR), 'shìchǎng');
  });
});

describe('Wave 22D-5: Explicit review session phases & Reading Aids Produce guard', () => {
  it('cancels requeue timer and unlocks controls on mode switch or undo, and preserves Produce input on aid toggle', async () => {
    const listeners = new Map();
    const makeEl = (id = '', dataset = {}) => {
      const el = {
        id,
        dataset: { ...dataset },
        hidden: false,
        disabled: false,
        value: '',
        innerHTML: '',
        textContent: '',
        className: '',
        checked: false,
        classList: {
          add() {},
          remove() {},
          toggle() {},
          contains() { return false; },
        },
        setAttribute() {},
        removeAttribute() {},
        getAttribute() { return null; },
        focus() {},
        blur() {},
        remove() {},
        appendChild() {},
        closest() { return null; },
        querySelector(sel) {
          if (sel.startsWith('#')) return byId.get(sel.slice(1)) || null;
          return null;
        },
        querySelectorAll(sel) {
          if (sel === '[data-mode]') return [modeRecognise, modeProduce];
          if (sel === '[data-aid-mode]') return [aidShow];
          return [];
        },
        addEventListener(type, fn) {
          if (!listeners.has(el)) listeners.set(el, new Map());
          const map = listeners.get(el);
          if (!map.has(type)) map.set(type, []);
          map.get(type).push(fn);
        },
        click() {
          for (const fn of (listeners.get(el)?.get('click') || [])) {
            fn({ stopPropagation() {}, preventDefault() {}, target: el });
          }
        },
      };
      return el;
    };

    const viewEl = makeEl('view');
    const readerBar = makeEl('reader-bar');
    const stageEl = makeEl('review-stage');
    const undoBtn = makeEl('review-undo');
    const countEl = makeEl('review-count');
    const autoAudioEl = makeEl('review-auto-audio');
    const modeRecognise = makeEl('mode-rec', { mode: 'recognise' });
    const modeProduce = makeEl('mode-prod', { mode: 'produce' });
    const aidShow = makeEl('aid-show', { aidMode: 'show' });
    const cardAnswer = makeEl('card-answer');
    const cardGrades = makeEl('card-grades');
    const cardFace = makeEl('card-face');
    const cardHear = makeEl('card-hear');
    const revealBtn = makeEl('review-reveal');
    const clozeInput = makeEl('cloze-answer');
    const clozeCheck = makeEl('cloze-check');

    const byId = new Map([
      ['view', viewEl],
      ['reader-bar', readerBar],
      ['review-stage', stageEl],
      ['review-undo', undoBtn],
      ['review-count', countEl],
      ['review-auto-audio', autoAudioEl],
      ['card-answer', cardAnswer],
      ['card-grades', cardGrades],
      ['card-face', cardFace],
      ['card-hear', cardHear],
      ['review-reveal', revealBtn],
      ['cloze-answer', clozeInput],
      ['cloze-check', clozeCheck],
    ]);

    const origDocument = globalThis.document;
    const origFetch = globalThis.fetch;
    const origWindow = globalThis.window;
    const fetchCalls = [];

    globalThis.document = {
      body: makeEl('body'),
      getElementById: (id) => byId.get(id) || null,
      querySelector: (sel) => {
        if (sel.startsWith('#')) return byId.get(sel.slice(1)) || null;
        return null;
      },
      querySelectorAll: (sel) => {
        if (sel === '[data-mode]') return [modeRecognise, modeProduce];
        if (sel === '[data-aid-mode]') return [aidShow];
        return [];
      },
      createElement: () => makeEl(),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = globalThis.window || {};
    globalThis.fetch = async (url, opts = {}) => {
      fetchCalls.push({ url: String(url), method: opts.method || 'GET' });
      if (String(url).includes('/api/review/undo')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => '' },
          text: async () => JSON.stringify({
            ok: true,
            card: { card_id: 1, term: 'casa', lemma: 'casa', gloss: 'house', context: 'Es una casa.' },
            due: 1,
          }),
        };
      }
      if (String(url).includes('/api/review/1')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => '' },
          text: async () => JSON.stringify({ review_id: 42, stage: 'learning', lapses: 1, leech: false }),
        };
      }
      if (String(url).includes('/api/status')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => '' },
          text: async () => JSON.stringify({ due: 1, new_ready: 0, words: 1 }),
        };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => '' },
        text: async () => JSON.stringify({
          cards: [{ card_id: 1, term: 'casa', lemma: 'casa', gloss: 'house', context: 'Es una casa.' }],
          due: 1,
          new_ready: 0,
          total_words: 1,
        }),
      };
    };

    try {
      await viewReview();
      assert.equal(currentReviewPhase(), 'idle');
      assert.equal(currentReviewCard().card_id, 1);

      // Reveal and grade Again on the single remaining card -> enters requeue_pause
      revealCard();
      await gradeCard('again');
      assert.equal(currentReviewPhase(), 'requeue_pause');
      assert.equal(undoBtn.disabled, false);

      // Switching mode during requeue_pause finalizes requeue cleanly without wedging
      modeProduce.click();
      assert.equal(currentReviewPhase(), 'idle');
      assert.equal(currentReviewCard().card_id, 1);
      assert.equal(currentReviewCard()._relearning, true);

      // Toggling Reading Aids in Produce mode does not clear #cloze-answer or call /api/review/cloze
      clozeInput.value = 'cas';
      const clozeCallsBefore = fetchCalls.filter((c) => c.url.includes('/api/review/cloze')).length;
      const stageBefore = stageEl.innerHTML;
      aidShow.click();
      assert.equal(clozeInput.value, 'cas');
      assert.equal(stageEl.innerHTML, stageBefore);
      assert.equal(fetchCalls.filter((c) => c.url.includes('/api/review/cloze')).length, clozeCallsBefore);

      // Grade Again again -> enter requeue_pause, then Undo during requeue_pause
      revealCard();
      await gradeCard('again');
      assert.equal(currentReviewPhase(), 'requeue_pause');
      await undoLastReview();
      assert.equal(currentReviewPhase(), 'idle');
      assert.equal(currentReviewCard().card_id, 1);
    } finally {
      globalThis.document = origDocument;
      globalThis.fetch = origFetch;
      globalThis.window = origWindow;
    }
  });
});

describe('Wave 22D-6: Article IPA map caching and inline hydration fallback', () => {
  it('stores article IPA separately from localEntry and hydrates .ipa-cue with precedence', async () => {
    const origFetch = globalThis.fetch;
    const origDocument = globalThis.document;
    invalidateGlossary();

    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/glossary/article/es-demo')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => '' },
          text: async () => JSON.stringify({
            slug: 'es-demo',
            entries: {
              'w:casa': [{ term: 'casa', gloss: 'house', ipa: '/ˈkasa-override/' }],
            },
            count: 1,
            ipa: {
              'w:la': '/la/',
              'w:hablaban': '/aˈβlaβan/',
              'w:casa': '/ˈkasa/',
            },
          }),
        };
      }
      return { ok: true, status: 200, headers: { get: () => '' }, text: async () => '{}' };
    };

    const insertedCues = [];
    const makeWordEl = (word) => ({
      dataset: { word },
      nextElementSibling: null,
      insertAdjacentElement(pos, cue) {
        if (pos === 'afterend') {
          this.nextElementSibling = cue;
          insertedCues.push({ word, ipa: cue.textContent, ariaHidden: cue.attrs['aria-hidden'] });
        }
      },
    });

    globalThis.document = {
      createElement() {
        return {
          className: '',
          textContent: '',
          attrs: {},
          classList: { contains: (c) => c === 'ipa-cue' },
          setAttribute(k, v) { this.attrs[k] = v; },
        };
      },
    };

    try {
      await preloadArticleGlossary('es-demo');
      // IPA-only words must NOT appear in localEntry
      assert.equal(localEntry('la', 'es-demo'), null);
      assert.equal(localEntry('hablaban', 'es-demo'), null);
      assert.equal(localIpa('la', 'es-demo'), '/la/');
      assert.equal(localIpa('hablaban', 'es-demo'), '/aˈβlaβan/');

      // Lexicon entry still resolves via localEntry
      assert.equal(localEntry('casa', 'es-demo').ipa, '/ˈkasa-override/');

      const nodes = [makeWordEl('la'), makeWordEl('casa'), makeWordEl('hablaban')];
      hydrateInlineIpaCuesForState('es-demo', { article: { slug: 'es-demo' }, pair: ES_PAIR }, {
        prose: {},
        pair: ES_PAIR,
        nodes,
      });

      assert.deepEqual(insertedCues, [
        { word: 'la', ipa: '/la/', ariaHidden: 'true' },
        { word: 'casa', ipa: '/ˈkasa-override/', ariaHidden: 'true' },
        { word: 'hablaban', ipa: '/aˈβlaβan/', ariaHidden: 'true' },
      ]);

      invalidateGlossary();
      assert.equal(localIpa('la', 'es-demo'), '');
    } finally {
      globalThis.fetch = origFetch;
      globalThis.document = origDocument;
      invalidateGlossary();
    }
  });
});

describe('Wave 22D follow-up: popover save vs. concurrent lookup re-render race', () => {
  function setupPopoverDom() {
    const makeEl = (extra = {}) => {
      const listeners = {};
      return {
        textContent: '',
        innerHTML: '',
        hidden: false,
        disabled: false,
        offsetWidth: 320,
        offsetHeight: 200,
        style: {},
        attrs: {},
        classList: { contains: () => false, add() {}, remove() {}, toggle() {} },
        setAttribute(k, v) { this.attrs[k] = String(v); },
        getAttribute(k) { return this.attrs[k] ?? null; },
        removeAttribute(k) { delete this.attrs[k]; },
        getBoundingClientRect() { return { left: 20, top: 80, bottom: 100, height: 20 }; },
        focus() {},
        contains() { return false; },
        addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
        click() { for (const fn of listeners.click || []) fn(); },
        ...extra,
      };
    };

    const dynamicButtons = {};
    const actionsEl = makeEl();
    Object.defineProperty(actionsEl, 'innerHTML', {
      get() { return this._html || ''; },
      set(html) {
        this._html = String(html || '');
        for (const key of Object.keys(dynamicButtons)) delete dynamicButtons[key];
        for (const id of ['pop-save', 'pop-say', 'pop-deep', 'pop-explain']) {
          const re = new RegExp(`<button([^>]*)id="${id}"([^>]*)>([^<]*)</button>`);
          const m = this._html.match(re);
          if (m) {
            const attrStr = `${m[1]} ${m[2]}`;
            const parsedAttrs = {};
            if (/aria-disabled="true"/.test(attrStr)) parsedAttrs['aria-disabled'] = 'true';
            if (/aria-busy="true"/.test(attrStr)) parsedAttrs['aria-busy'] = 'true';
            dynamicButtons[`#${id}`] = makeEl({
              id,
              disabled: /(?:^|\s)disabled(?:\s|=|$)/.test(attrStr),
              attrs: parsedAttrs,
              textContent: m[3],
            });
          }
        }
      },
    });

    const staticEls = {
      '#popover': makeEl({ hidden: false }),
      '#pop-term': makeEl(),
      '#pop-sub': makeEl(),
      '#pop-body': makeEl(),
      '#pop-actions': actionsEl,
      '#live-polite': makeEl(),
      '#live-assertive': makeEl(),
      '.topbar': makeEl({ getBoundingClientRect: () => ({ height: 64 }) }),
    };

    const lookupEl = (sel) => dynamicButtons[sel] || staticEls[sel] || null;
    globalThis.document = {
      body: { classList: { contains: () => false } },
      activeElement: null,
      querySelector: lookupEl,
      querySelectorAll: () => [],
      getElementById: (id) => lookupEl(`#${id}`),
      createElement: () => makeEl(),
    };
    globalThis.window = {
      scrollX: 0,
      scrollY: 0,
      innerWidth: 1280,
      innerHeight: 800,
      dispatchEvent() {},
    };
    return { makeEl, dynamicButtons };
  }

  it('keeps #pop-save in Saving… state across concurrent paintEntry until /api/word/save resolves', async () => {
    const origFetch = globalThis.fetch;
    const origDocument = globalThis.document;
    const origWindow = globalThis.window;
    const { makeEl, dynamicButtons } = setupPopoverDom();

    let saveCalls = 0;
    let resolveSave;
    globalThis.fetch = (url) => {
      if (String(url).endsWith('/api/word/save')) {
        saveCalls += 1;
        return new Promise((resolve) => { resolveSave = resolve; });
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ due: 1, new_ready: 0 }),
      });
    };

    try {
      const savedTerm = new Set();
      const anchor = makeEl();
      const ctx = {
        word: 'ventana',
        sentence: 'La ventana está abierta.',
        slug: 'es-demo',
        anchor,
        savedTerm,
        pair: ES_PAIR,
        contextRuns: [{ role: 'target', text: 'La ventana está abierta.' }],
      };

      // 1. Provisional entry renders Save word
      paintEntry({ term: 'ventana', lemma: 'ventana', gloss: 'window' }, { ...ctx, provisional: true });
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), null);
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Save word');

      // 2. User clicks Save word while /api/word/save is still in flight
      dynamicButtons['#pop-save'].click();
      assert.equal(saveCalls, 1);
      assert.equal(dynamicButtons['#pop-save'].disabled, false);
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), 'true');
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-busy'), 'true');
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Saving…');
      assert.equal(savedTerm.has('ventana'), false, 'savedTerm must not be mutated before save persists');

      // 3. Concurrent /api/word/lookup resolves and calls paintEntry before save finishes
      paintEntry({ term: 'ventana', lemma: 'ventana', gloss: 'window', pos: 'noun' }, { ...ctx, provisional: false });
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), 'true');
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-busy'), 'true');
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Saving…', 're-rendered button must NOT show Saved prematurely');
      assert.equal(savedTerm.has('ventana'), false);

      // Clicking again while in flight must not duplicate /api/word/save
      dynamicButtons['#pop-save'].click();
      assert.equal(saveCalls, 1);

      // 4. /api/word/save finally resolves and persists
      resolveSave({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ id: 1, total: 1 }),
      });
      await new Promise((r) => setTimeout(r, 0));

      assert.equal(savedTerm.has('ventana'), true);
      assert.equal(dynamicButtons['#pop-save'].disabled, false);
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), 'true');
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-busy'), null);
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Saved');
    } finally {
      globalThis.fetch = origFetch;
      globalThis.document = origDocument;
      globalThis.window = origWindow;
    }
  });

  it('re-enables and allows retry on re-rendered #pop-save when /api/word/save fails', async () => {
    const origFetch = globalThis.fetch;
    const origDocument = globalThis.document;
    const origWindow = globalThis.window;
    const { makeEl, dynamicButtons } = setupPopoverDom();

    let saveCalls = 0;
    let rejectFirstSave;
    globalThis.fetch = (url) => {
      if (String(url).endsWith('/api/word/save')) {
        saveCalls += 1;
        if (saveCalls === 1) {
          return new Promise((_resolve, reject) => { rejectFirstSave = reject; });
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ id: 2, total: 1 }),
        });
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ due: 1, new_ready: 0 }),
      });
    };

    try {
      const savedTerm = new Set();
      const anchor = makeEl();
      const ctx = {
        word: 'puerta',
        sentence: 'La puerta está cerrada.',
        slug: 'es-demo',
        anchor,
        savedTerm,
        pair: ES_PAIR,
      };

      paintEntry({ term: 'puerta', lemma: 'puerta', gloss: 'door' }, { ...ctx, provisional: true });
      dynamicButtons['#pop-save'].click();
      // Full lookup re-renders #pop-save while first save is in flight
      paintEntry({ term: 'puerta', lemma: 'puerta', gloss: 'door', pos: 'noun' }, { ...ctx, provisional: false });
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), 'true');
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Saving…');

      // First save fails
      rejectFirstSave(new Error('network blip'));
      await new Promise((r) => setTimeout(r, 0));

      assert.equal(savedTerm.has('puerta'), false);
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), null);
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Save word');

      // Clicking the re-rendered button retries and succeeds
      dynamicButtons['#pop-save'].click();
      await new Promise((r) => setTimeout(r, 0));
      assert.equal(saveCalls, 2);
      assert.equal(savedTerm.has('puerta'), true);
      assert.equal(dynamicButtons['#pop-save'].getAttribute('aria-disabled'), 'true');
      assert.equal(dynamicButtons['#pop-save'].textContent, 'Saved');
    } finally {
      globalThis.fetch = origFetch;
      globalThis.document = origDocument;
      globalThis.window = origWindow;
    }
  });
});

