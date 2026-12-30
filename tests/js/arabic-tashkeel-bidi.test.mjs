import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { extractPlainText } from '../../packages/ui/static/js/lib/dom.js';
import { renderInlineAidHtml } from '../../packages/ui/static/js/lib/inline-aid.js';
import {
  baseTextAttrs,
  contextTextAttrs,
  hydrateLanguage,
  isRegisteredReadingAid,
  proseDirection,
  readingTextAttrs,
  registeredReadingAidIds,
  registeredReadingAids,
  setContextTextAttrs,
  setLanguagePair,
  wrapBdi,
} from '../../packages/ui/static/js/lib/language.js';
import { resolveReadingAidKind } from '../../packages/ui/static/js/lib/markdown.js';
import { currentAdaptiveRubyKey } from '../../packages/ui/static/js/components/adaptive-prose.js';
import { buildEntryBodyHtml } from '../../packages/ui/static/js/components/lookup-entry-view.js';
import { syncShellPrefs } from '../../packages/ui/static/js/components/shell.js';
import {
  defaultFocusItemHtml,
  renderBlock,
  renderParagraph,
  renderRail,
  renderToc,
  sentenceContextAround,
  stripInlineAid,
  targetWordsHtml,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import { cardEditAidFields, cardEditRowHtml, cardRowHtml, deckAidChipsHtml } from '../../packages/ui/static/js/views/cards.js';
import { aidChipsHtml, buildCardStageHtml, cardsShellHtml, reviewSummaryHtml } from '../../packages/ui/static/js/views/study-tabs.js';
import { highlightIn } from '../../packages/ui/static/js/lib/study-text.js';
import { articleCard, emptyLibraryHtml } from '../../packages/ui/static/js/views/library/templates.js';
import { renderJobCardHtml } from '../../packages/ui/static/js/lib/job-card.js';
import { weaveExampleHtml } from '../../packages/ui/static/js/lib/weave-controls.js';
import { TTS_SAMPLES } from '../../packages/ui/static/js/modals/settings-tts/presets.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  native_name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [],
};

const AR_PROFILE = {
  code: 'ar',
  name: 'Arabic',
  native_name: 'العربية',
  script: 'arabic',
  direction: 'rtl',
  word_spaced: true,
  reading_aids: [
    {
      id: 'tashkeel',
      label: 'Tashkeel',
      kind: 'inline',
      default_mode: 'adaptive',
      applies_to: 'target',
      modes: ['adaptive', 'all', 'off'],
      strip_pattern: '[\\u064b-\\u065f\\u0670]',
      card_field: 'reading',
      card_label: 'Transliteration',
      card_placeholder: 'Latin transliteration (e.g. kitāb)',
    },
  ],
};

const JA_PROFILE = {
  code: 'ja',
  name: 'Japanese',
  native_name: '日本語',
  script: 'cjk',
  direction: 'ltr',
  word_spaced: false,
  reading_aids: [
    {
      id: 'furigana',
      label: 'Furigana',
      kind: 'ruby',
      default_mode: 'adaptive',
      applies_to: 'both',
      modes: ['adaptive', 'all', 'off'],
      card_field: 'reading',
      card_label: 'Reading (furigana)',
      card_placeholder: 'Reading (hiragana, pinyin…)',
      hydrate_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf\\u3005]',
      split_trailing_okurigana: true,
      aid_script_pattern: '[\\u3040-\\u309f\\u30a0-\\u30ff]',
    },
  ],
};

const EN_AR = {
  id: 'en-ar',
  base: EN_PROFILE,
  target: AR_PROFILE,
  reading_aids: [{ ...AR_PROFILE.reading_aids[0], lang: 'ar', role: 'target' }],
};

const AR_EN = {
  id: 'ar-en',
  base: AR_PROFILE,
  target: EN_PROFILE,
  reading_aids: [],
};

describe('Data-driven reading-aid registry & RTL/bidi helpers', () => {
  it('registers both ruby and inline reading aids from hydrated profiles', () => {
    hydrateLanguage({
      profiles: [EN_PROFILE, AR_PROFILE, JA_PROFILE],
      pairs: [EN_AR, AR_EN],
      active: EN_AR,
    });
    const ids = registeredReadingAidIds();
    assert.ok(ids.includes('tashkeel'));
    assert.ok(ids.includes('furigana'));
    assert.equal(isRegisteredReadingAid('tashkeel'), true);
    assert.equal(isRegisteredReadingAid('furigana'), true);
    assert.equal(isRegisteredReadingAid('unknown_aid'), false);
    const inlineOnly = registeredReadingAids({ kinds: ['inline'] });
    assert.ok(inlineOnly.some((a) => a.id === 'tashkeel' && a.kind === 'inline'));
    assert.ok(!inlineOnly.some((a) => a.id === 'furigana'));
  });

  it('provides contextTextAttrs, setContextTextAttrs, wrapBdi, and readingTextAttrs', () => {
    setLanguagePair(EN_AR);
    assert.equal(contextTextAttrs(), 'dir="auto"');
    assert.equal(baseTextAttrs(EN_AR), 'lang="en" dir="ltr"');
    assert.equal(baseTextAttrs(AR_EN), 'lang="ar" dir="rtl"');
    assert.equal(readingTextAttrs('kitāb', EN_AR), 'lang="ar-Latn" dir="ltr"');
    assert.equal(readingTextAttrs('', EN_AR), 'lang="ar-Latn" dir="ltr"');
    assert.equal(wrapBdi('كِتَاب <1>'), '<bdi>كِتَاب &lt;1&gt;</bdi>');
    assert.equal(wrapBdi('<b>ok</b>', { escaped: true, attrs: 'dir="auto"' }), '<bdi dir="auto"><b>ok</b></bdi>');

    const attrs = new Map([['lang', 'ar'], ['dir', 'rtl']]);
    const el = {
      setAttribute(k, v) { attrs.set(k, v); },
      removeAttribute(k) { attrs.delete(k); },
    };
    setContextTextAttrs(el);
    assert.equal(attrs.get('dir'), 'auto');
    assert.equal(attrs.has('lang'), false);
  });

  it('resolveReadingAidKind returns tashkeel on en-ar and never pinyin on ar-en', () => {
    assert.equal(resolveReadingAidKind('kitāb', EN_AR), 'tashkeel');
    assert.notEqual(resolveReadingAidKind('book', AR_EN), 'pinyin');
  });
});

describe('Inline Arabic tashkeel rendering, shell sync, and punctuation', () => {
  it('renders vocalized Arabic words with dual full/bare spans and leaves unvocalized words plain', () => {
    setLanguagePair(EN_AR);
    assert.equal(stripInlineAid('مَرْحَباً', '[\\u064b-\\u065f\\u0670]'), 'مرحبا');
    const html = targetWordsHtml('مَرْحَباً مرحبا', null, null, EN_AR);
    assert.ok(html.includes('data-aid-kind="tashkeel"'));
    assert.ok(html.includes('data-vocalized="مَرْحَباً"'));
    assert.ok(html.includes('data-stripped="مرحبا"'));
    assert.ok(html.includes('<span class="aid-inline-full">مَرْحَباً</span><span class="aid-inline-bare">مرحبا</span>'));
    assert.equal(html.includes('aria-hidden="true"'), false);
    // Unvocalized word should not emit dual spans
    assert.ok(html.includes('data-word="مرحبا" tabindex="0" role="button">مرحبا</span>'));
  });

  it('strips .aid-inline-bare in extractPlainText and splits Arabic ؟/؛ in sentenceContextAround', () => {
    const makeText = (textContent) => ({ nodeType: 3, textContent });
    const makeEl = (tag, classes = [], children = []) => {
      const attrs = new Map();
      const clsSet = new Set(classes);
      const el = {
        nodeType: 1,
        tagName: tag.toUpperCase(),
        classList: {
          contains: (c) => clsSet.has(c),
          [Symbol.iterator]: () => clsSet[Symbol.iterator](),
        },
        childNodes: children,
        children: children.filter((c) => c.nodeType === 1),
        get textContent() { return this.childNodes.map((c) => c.textContent).join(''); },
        setAttribute(k, v) { attrs.set(k, v); },
        getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
        hasAttribute(k) { return attrs.has(k); },
        removeAttribute(k) { attrs.delete(k); },
        matches(sel) {
          return sel.split(',').some((part) => {
            const p = part.trim();
            return p.startsWith('.') ? clsSet.has(p.slice(1)) : tag.toLowerCase() === p.toLowerCase();
          });
        },
        querySelectorAll(sel) {
          const out = [];
          const walk = (n) => {
            for (const ch of (n.childNodes || [])) {
              if (ch.nodeType === 1) {
                if (ch.matches(sel)) out.push(ch);
                walk(ch);
              }
            }
          };
          walk(this);
          return out;
        },
        querySelector(sel) {
          if (sel.startsWith('[') && sel.endsWith(']')) {
            const attr = sel.slice(1, -1);
            const walk = (n) => {
              for (const ch of (n.childNodes || [])) {
                if (ch.nodeType === 1) {
                  if (ch.hasAttribute(attr)) return ch;
                  const nested = walk(ch);
                  if (nested) return nested;
                }
              }
              return null;
            };
            return walk(this);
          }
          return this.querySelectorAll(sel)[0] || null;
        },
        contains(target) {
          if (this === target) return true;
          return this.childNodes.some((ch) => (ch === target) || (ch.contains && ch.contains(target)));
        },
        remove() {
          if (!this.parentNode) return;
          const idx = this.parentNode.childNodes.indexOf(this);
          if (idx >= 0) this.parentNode.childNodes.splice(idx, 1);
          this.parentNode.children = this.parentNode.childNodes.filter((c) => c.nodeType === 1);
        },
        cloneNode() {
          const clonedChildren = this.childNodes.map((ch) => (ch.cloneNode ? ch.cloneNode(true) : makeText(ch.textContent)));
          const copy = makeEl(tag, [...clsSet], clonedChildren);
          for (const [k, v] of attrs.entries()) copy.setAttribute(k, v);
          for (const ch of clonedChildren) ch.parentNode = copy;
          return copy;
        },
        closest(sel) {
          let cur = this;
          while (cur) {
            if (cur.matches && cur.matches(sel)) return cur;
            cur = cur.parentNode || null;
          }
          return null;
        },
      };
      for (const ch of children) ch.parentNode = el;
      return el;
    };

    const fullSpan = makeEl('span', ['aid-inline-full'], [makeText('مَرْحَباً')]);
    const bareSpan = makeEl('span', ['aid-inline-bare'], [makeText('مرحبا')]);
    const wordEl = makeEl('span', ['w', 'aid-inline', 'aid-tashkeel'], [fullSpan, bareSpan]);
    assert.equal(extractPlainText(wordEl), 'مَرْحَباً');

    const sentEl = makeEl('span', ['sent'], [
      makeEl('span', ['es'], [makeText('كَيْفَ حَالُكَ؟ '), wordEl, makeText(' بِكَ؛ شُكْراً.')]),
    ]);
    const prevDocument = globalThis.document;
    const prevNodeFilter = globalThis.NodeFilter;
    globalThis.NodeFilter = { SHOW_TEXT: 4 };
    globalThis.document = {
      createTreeWalker(root) {
        const texts = [];
        const walk = (n) => {
          for (const ch of (n.childNodes || [])) {
            if (ch.nodeType === 3) texts.push(ch);
            else walk(ch);
          }
        };
        walk(root);
        let idx = 0;
        return { nextNode: () => (idx < texts.length ? texts[idx++] : null) };
      },
    };
    try {
      const ctx = sentenceContextAround(wordEl);
      assert.equal(ctx.text, 'مَرْحَباً بِكَ؛');
    } finally {
      globalThis.document = prevDocument;
      globalThis.NodeFilter = prevNodeFilter;
    }
  });

  it('syncShellPrefs manages aid-tashkeel-* classes and data-aid-tashkeel dynamically', () => {
    const classSet = new Set();
    const bodyAttrs = new Map();
    const prevDocument = globalThis.document;
    globalThis.document = {
      documentElement: {
        dataset: {},
        style: { setProperty() {} },
        setAttribute() {},
      },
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
      querySelectorAll: () => [],
    };
    try {
      const aid = { id: 'tashkeel', kind: 'inline', lang: 'ar', modes: ['adaptive', 'all', 'off'] };
      syncShellPrefs({
        theme: 'paper',
        size: 18,
        readingMode: 'bilingual',
        glossMode: 'adaptive',
        readingAids: [aid],
        getReadingAidMode: () => 'adaptive',
      });
      assert.equal(classSet.has('aid-tashkeel-adaptive'), true);
      assert.equal(bodyAttrs.get('data-aid-tashkeel'), 'adaptive');
      assert.equal(classSet.has('has-ruby-active'), false);
      assert.equal(currentAdaptiveRubyKey(globalThis.document.body.classList), 'tashkeel');

      syncShellPrefs({
        theme: 'paper',
        size: 18,
        readingMode: 'bilingual',
        glossMode: 'adaptive',
        readingAids: [aid],
        getReadingAidMode: () => 'off',
      });
      assert.equal(classSet.has('aid-tashkeel-off'), true);
      assert.equal(classSet.has('aid-tashkeel-adaptive'), false);
      assert.equal(bodyAttrs.get('data-aid-tashkeel'), 'off');
    } finally {
      globalThis.document = prevDocument;
    }
  });
});

describe('Arabic LTR readings, bidi markup, and native TTS samples', () => {
  it('renders LTR readings and Arabic labels in cards, rail, and study-tabs', () => {
    setLanguagePair(EN_AR);
    const fields = cardEditAidFields({ term: 'كِتَاب', reading: 'kitāb' }, EN_AR.reading_aids);
    const readingField = fields.find((f) => f.name === 'reading');
    assert.ok(readingField);
    assert.equal(readingField.label, 'Transliteration');
    assert.ok(readingField.placeholder.includes('kitāb'));
    assert.ok(readingField.attrs.includes('dir="ltr"'));

    const chipHtml = deckAidChipsHtml({ term: 'كِتَاب', reading: 'kitāb' }, EN_AR);
    assert.ok(chipHtml.includes('aid-tashkeel'));
    assert.ok(chipHtml.includes('dir="ltr"'));
    assert.ok(!chipHtml.includes('aid-pinyin'));

    const studyChipHtml = aidChipsHtml({ term: 'كِتَاب', reading: 'kitāb' });
    assert.ok(studyChipHtml.includes('dir="ltr"'));

    const editHtml = cardEditRowHtml({ id: 1, term: 'كِتَاب', gloss: 'book', context: 'I read كِتَاب.', note: 'noun' }, EN_AR.reading_aids);
    assert.ok(editHtml.includes('id="edit-context-1" name="context" dir="auto"'));
    assert.ok(editHtml.includes('id="edit-gloss-1" name="gloss" lang="en" dir="ltr"'));

    const rowHtml = cardRowHtml({ id: 1, term: 'كِتَاب', gloss: 'book', context: 'I read كِتَاب.', note: 'noun', stage: 'new' });
    assert.ok(rowHtml.includes('class="deck-context" dir="auto"'));
    assert.ok(rowHtml.includes('class="deck-gloss" lang="en" dir="ltr"'));

    const stageHtml = buildCardStageHtml(
      { id: 1, term: 'كِتَاب', gloss: 'book', context: 'I read كِتَاب yesterday.', stage: 'new' },
      { isProduce: false, blank: null, langLabel: 'Arabic', index: 0, total: 1 },
    );
    assert.ok(stageHtml.includes('class="context" dir="auto"'));
    assert.ok(highlightIn('I read كِتَاب yesterday.', 'كِتَاب').includes(`<bdi><b>${renderInlineAidHtml('كِتَاب', EN_AR)}</b></bdi>`));

    assert.ok(cardsShellHtml({ dueCount: 1, savedCount: 1, query: '' }).includes('id="cards-search" dir="auto"'));
    assert.ok(reviewSummaryHtml({
      reviewed: 1, accuracy: 100, elapsed: '5s', missed: [{ term: 'كِتَاب', gloss: 'book' }], practice: false,
    }).includes('class="muted" lang="en" dir="ltr"'));
  });

  it('isolates glosses, TOC, rail, library cards, job cards, and weave examples', () => {
    setLanguagePair(EN_AR);
    const paraHtml = renderParagraph(
      { spans: [{ lang: 'ar', text: 'كِتَابٌ', gloss: 'a book' }] },
      null,
      null,
      EN_AR,
    );
    assert.ok(paraHtml.includes('<bdi class="gloss" lang="en" dir="ltr">'));

    const tocHtml = renderToc({
      slug: 'ar-1',
      blocks: [
        { kind: 'h', level: 2, spans: [{ text: 'المقدمة' }] },
        { kind: 'h', level: 2, spans: [{ text: 'الخاتمة' }] },
      ],
    });
    assert.ok(tocHtml.includes('class="toc-link lvl-2"\n           dir="auto"'));

    const focusHtml = defaultFocusItemHtml({ es: 'كِتَاب', reading: 'kitāb', en: 'book' }, 'lang="ar" dir="rtl"', false, EN_AR);
    assert.ok(focusHtml.includes('aid-tashkeel" lang="ar-Latn" dir="ltr"'));
    assert.ok(focusHtml.includes('<span class="g" lang="en" dir="ltr">book</span>'));

    const railHtml = renderRail(
      { slug: 'ar-1', blocks: [], vocab: [{ term: 'كِتَاب', reading: 'kitāb', gloss: 'book' }], grammar: [{ title: 'Idafa', explanation: 'Construct state.' }] },
      EN_AR,
    );
    assert.ok(railHtml.includes('aid-tashkeel" lang="ar-Latn" dir="ltr"'));
    assert.ok(railHtml.includes('<strong lang="en" dir="ltr">Idafa</strong>'));

    const cardHtml = articleCard({
      slug: 'ar-1',
      title: 'قصة عربية',
      author: 'كاتب',
      preview: 'مقدمة القصة',
      stats: { words: 100, ratio: 0.5 },
    });
    assert.ok(cardHtml.includes('<h3 dir="auto">قصة عربية</h3>'));
    assert.ok(cardHtml.includes('<div class="byline" dir="auto">كاتب</div>'));
    assert.ok(cardHtml.includes('<p class="preview" dir="auto">مقدمة القصة</p>'));

    const emptyHtml = emptyLibraryHtml({ articles: [], words: 0 });
    assert.ok(emptyHtml.includes('text-align:start'));
    assert.ok(!emptyHtml.includes('text-align:left'));

    const jobHtml = renderJobCardHtml({ id: 'j1', title: 'مقال عربي', status: 'done', elapsed: 10 });
    assert.ok(jobHtml.includes('<h3 class="job-title" dir="auto"><bdi>مقال عربي</bdi></h3>'));

    assert.equal(weaveExampleHtml('Read **كِتَاب** (*book*)', 'ar'), 'Read <bdi><strong lang="ar">كِتَاب</strong></bdi> (<em>book</em>)');
  });

  it('includes native TTS_SAMPLES for ar, hi, it, pt, and ru', () => {
    for (const code of ['es', 'en', 'fr', 'de', 'ja', 'ko', 'zh', 'ar', 'hi', 'it', 'pt', 'ru']) {
      assert.equal(typeof TTS_SAMPLES[code], 'string');
      assert.ok(TTS_SAMPLES[code].trim().length > 10, `expected non-empty sample for ${code}`);
    }
    assert.ok(/[\u0600-\u06ff]/.test(TTS_SAMPLES.ar));
    assert.ok(/[\u0900-\u097f]/.test(TTS_SAMPLES.hi));
    assert.ok(/[\u0400-\u04ff]/.test(TTS_SAMPLES.ru));
    assert.notEqual(TTS_SAMPLES.it, TTS_SAMPLES.en);
    assert.notEqual(TTS_SAMPLES.pt, TTS_SAMPLES.en);
  });

  it('unifies Arabic inline tashkeel markup across rails, lookup popover, and saved deck without aria-hidden', () => {
    const AR_JA = { id: 'ar-ja', base: AR_PROFILE, target: JA_PROFILE, reading_aids: [] };
    assert.equal(proseDirection('target', AR_EN), 'ltr');
    assert.equal(proseDirection('bilingual', AR_EN), 'rtl');
    assert.equal(proseDirection('fade', AR_EN), 'rtl');
    assert.equal(proseDirection('target', AR_JA), 'ltr');
    assert.equal(proseDirection('bilingual', AR_JA), 'rtl');
    assert.equal(proseDirection('fade', AR_JA), 'rtl');
    assert.equal(proseDirection('target', EN_AR), 'rtl');
    assert.equal(proseDirection('bilingual', EN_AR), 'ltr');
    assert.equal(proseDirection('fade', EN_AR), 'ltr');

    setLanguagePair(EN_AR);
    const inlineHtml = renderInlineAidHtml('كِتَابٌ', EN_AR);
    assert.ok(inlineHtml.includes('class="aid-inline aid-tashkeel"'));
    assert.ok(inlineHtml.includes('<span class="aid-inline-full">كِتَابٌ</span><span class="aid-inline-bare">كتاب</span>'));
    assert.equal(inlineHtml.includes('aria-hidden="true"'), false);

    // Focus vocab rail keeps canonical data-save-term while rendering toggleable tashkeel
    const focusHtml = defaultFocusItemHtml({ es: 'كِتَابٌ', reading: 'kitāb', en: 'book' }, 'lang="ar" dir="rtl"', false, EN_AR);
    assert.ok(focusHtml.includes('data-save-term="كِتَابٌ"'));
    assert.ok(focusHtml.includes('<span class="aid-inline-full">كِتَابٌ</span><span class="aid-inline-bare">كتاب</span>'));
    assert.equal(focusHtml.includes('aria-hidden="true"'), false);

    // Recycled vocab rail
    const railHtml = renderRail(
      { slug: 'ar-1', blocks: [], vocab: [{ term: 'مَكْتَبَةٌ', reading: 'maktaba', gloss: 'library' }] },
      EN_AR,
    );
    assert.ok(railHtml.includes('<span class="aid-inline-full">مَكْتَبَةٌ</span><span class="aid-inline-bare">مكتبة</span>'));

    // Lookup popover example and related terms
    const popHtml = buildEntryBodyHtml(
      { gloss: 'book', reading: 'kitāb', example: 'قَرَأْتُ كِتَاباً', example_en: 'I read a book', related: ['مَكْتَبَةٌ'] },
      false,
      EN_AR,
    );
    assert.ok(popHtml.includes('popover-aid popover-reading aid-tashkeel'));
    assert.ok(popHtml.includes('<span class="aid-inline-full">قَرَأْتُ كِتَاباً</span><span class="aid-inline-bare">قرأت كتابا</span>'));
    assert.ok(popHtml.includes('<span class="aid-inline-full">مَكْتَبَةٌ</span><span class="aid-inline-bare">مكتبة</span>'));
    assert.equal(popHtml.includes('aria-hidden="true"'), false);

    // Saved deck card keeps canonical data-hear while rendering toggleable tashkeel
    const rowHtml = cardRowHtml({ id: 1, term: 'كِتَابٌ', lemma: 'كِتَاب', reading: 'kitāb', gloss: 'book', stage: 'new' });
    assert.ok(rowHtml.includes('data-hear="كِتَابٌ"'));
    assert.ok(rowHtml.includes('<span class="aid-inline-full">كِتَابٌ</span><span class="aid-inline-bare">كتاب</span>'));

    // Quote block renders as <blockquote> with sentence read-aloud controls
    const quoteHtml = renderBlock(
      { kind: 'quote', spans: [{ lang: 'ar', text: 'السَّلَامُ عَلَيْكُمْ.' }] },
      3,
      null,
      null,
      EN_AR,
    );
    assert.ok(quoteHtml.startsWith('<blockquote data-block="3">'));
    assert.ok(quoteHtml.includes('class="sent-play"'));
    assert.ok(quoteHtml.endsWith('</blockquote>'));

    // style.css hides secondary chips under data-aid-inline="off" and styles .prose blockquote
    const rootDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
    const css = fs.readFileSync(path.join(rootDir, 'packages/ui/static/style.css'), 'utf8');
    assert.ok(css.includes('body[data-aid-inline="off"] .reading-aid:not(.aid-ipa)'));
    assert.ok(css.includes('body[data-aid-inline="off"] .popover-aid:not(.aid-ipa)'));
    assert.ok(css.includes('body[data-aid-inline="off"] .deck-aid:not(.aid-ipa)'));
    assert.ok(css.includes('.prose blockquote'));
  });
});
