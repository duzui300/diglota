import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  activeReadingAids,
  compileReadingAidRegex,
  normalizeReadingAid,
} from '../../packages/ui/static/js/lib/language-reading-aids.js';
import {
  NON_SPACED_CHAR_RE,
  isNonSpacedProfile,
  splitTargetTokens,
} from '../../packages/ui/static/js/lib/language-tokenize.js';
import { countSelectionWords } from '../../packages/ui/static/js/lib/text-utils.js';
import { mdInline, resolveReadingAidKind, resolveRubyAidKind } from '../../packages/ui/static/js/lib/markdown.js';
import { syncShellPrefs } from '../../packages/ui/static/js/components/shell.js';
import {
  createRubyElement,
  stripInlineAid,
  targetWordsHtml,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import { hydrateInlineRubyAidsForState, lookupHydrationAid } from '../../packages/ui/static/js/views/reader/aid-hydration.js';
import { cardEditAidFields } from '../../packages/ui/static/js/views/cards.js';
import { cacheLocalEntry, invalidateGlossary } from '../../packages/ui/static/js/lib/glossary-cache.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [],
};

const HE_NIQQUD_AID = {
  id: 'niqqud',
  label: 'Niqqud',
  kind: 'inline',
  default_mode: 'adaptive',
  applies_to: 'target',
  modes: ['adaptive', 'all', 'off'],
  strip_pattern: '[\\u0591-\\u05c7]',
  card_field: 'reading',
  card_label: 'Hebrew transliteration',
  card_placeholder: 'e.g. shalom',
  card_lang: 'he-Latn',
};

const HE_PROFILE = {
  code: 'he',
  name: 'Hebrew',
  script: 'hebrew',
  direction: 'rtl',
  word_spaced: true,
  reading_aids: [HE_NIQQUD_AID],
};

const TH_RTGS_AID = {
  id: 'rtgs',
  label: 'RTGS',
  kind: 'ruby',
  default_mode: 'adaptive',
  applies_to: 'target',
  modes: ['adaptive', 'all', 'off'],
  card_field: 'reading',
  card_label: 'Thai romanization',
  card_placeholder: 'e.g. sawatdi',
  card_lang: 'th-Latn',
  hydrate_script_pattern: '[\\u0e00-\\u0e7f]',
  aid_script_pattern: '[A-Za-z]',
  base_script_pattern: '[\\u0e00-\\u0e7f]',
};

const TH_PROFILE = {
  code: 'th',
  name: 'Thai',
  script: 'thai',
  direction: 'ltr',
  word_spaced: false,
  reading_aids: [TH_RTGS_AID],
};

const EN_HE = { id: 'en-he', base: EN_PROFILE, target: HE_PROFILE, reading_aids: [{ ...HE_NIQQUD_AID, lang: 'he', role: 'target' }] };
const EN_TH = { id: 'en-th', base: EN_PROFILE, target: TH_PROFILE, reading_aids: [{ ...TH_RTGS_AID, lang: 'th', role: 'target' }] };

describe('Declarative reading aids (synthetic inline & ruby)', () => {
  it('normalizeReadingAid preserves declarative fields and compileReadingAidRegex rejects invalid regexes safely', () => {
    const normalized = normalizeReadingAid(HE_NIQQUD_AID, 'target', 'he');
    assert.equal(normalized.strip_pattern, '[\\u0591-\\u05c7]');
    assert.equal(normalized.card_field, 'reading');
    assert.equal(normalized.card_label, 'Hebrew transliteration');
    assert.equal(normalized.card_placeholder, 'e.g. shalom');
    assert.equal(normalized.card_lang, 'he-Latn');

    assert.equal(compileReadingAidRegex(''), null);
    assert.equal(compileReadingAidRegex('[unclosed'), null);
    assert.ok(compileReadingAidRegex('[\\u0591-\\u05c7]') instanceof RegExp);
  });

  it('renders synthetic Hebrew niqqud inline aid and falls back safely on invalid strip_pattern', () => {
    assert.equal(stripInlineAid('שָׁלוֹם', HE_NIQQUD_AID), 'שלום');
    const html = targetWordsHtml('שָׁלוֹם שלום', null, null, EN_HE);
    assert.ok(html.includes('class="w aid-inline aid-niqqud"'));
    assert.ok(html.includes('data-aid-kind="niqqud"'));
    assert.ok(html.includes('<span class="aid-inline-full">שָׁלוֹם</span><span class="aid-inline-bare">שלום</span>'));
    assert.equal(html.includes('aria-hidden="true"'), false);
    assert.ok(html.includes('data-word="שלום" tabindex="0" role="button">שלום</span>'));

    // Invalid regex in strip_pattern falls back gracefully to plain rendering
    const brokenPair = {
      id: 'en-he-broken',
      base: EN_PROFILE,
      target: HE_PROFILE,
      reading_aids: [{ ...HE_NIQQUD_AID, id: 'broken_inline', strip_pattern: '[unclosed', lang: 'he', role: 'target' }],
    };
    const plainHtml = targetWordsHtml('שָׁלוֹם', null, null, brokenPair);
    assert.equal(plainHtml.includes('aid-inline'), false);
    assert.ok(plainHtml.includes('שָׁלוֹם'));
  });

  it('resolves markdown, card edit fields, hydration, and shell sync for synthetic aids without shared code edits', () => {
    // Markdown ruby & reading resolution
    assert.equal(resolveRubyAidKind('สวัสดี', 'sawatdi', EN_TH), 'rtgs');
    assert.ok(mdInline('{สวัสดี|sawatdi}', EN_TH).includes('<ruby class="aid-rtgs">สวัสดี<rp>(</rp><rt class="reading-aid">sawatdi</rt><rp>)</rp></ruby>'));
    assert.equal(resolveReadingAidKind('shalom', EN_HE), 'niqqud');
    assert.equal(resolveReadingAidKind('sawatdi', EN_TH), 'rtgs');

    // Card edit fields
    const heFields = cardEditAidFields({ term: 'שָׁלוֹם', reading: 'shalom' }, activeReadingAids(EN_HE));
    const heReading = heFields.find((f) => f.name === 'reading');
    assert.equal(heReading?.label, 'Hebrew transliteration');
    assert.equal(heReading?.placeholder, 'e.g. shalom');
    assert.equal(heReading?.attrs, 'lang="he-Latn"');

    const thFields = cardEditAidFields({ term: 'สวัสดี', reading: 'sawatdi' }, activeReadingAids(EN_TH));
    const thReading = thFields.find((f) => f.name === 'reading');
    assert.equal(thReading?.label, 'Thai romanization');
    assert.equal(thReading?.placeholder, 'e.g. sawatdi');
    assert.equal(thReading?.attrs, 'lang="th-Latn"');

    // Hydration with hydrate_script_pattern
    hydrateLanguage({ active: EN_TH, pairs: [EN_TH, EN_HE], profiles: [EN_PROFILE, TH_PROFILE, HE_PROFILE] });
    invalidateGlossary();
    cacheLocalEntry('สวัสดี', { term: 'สวัสดี', gloss: 'hello', reading: 'sawatdi' }, 'th-lesson', { pair: EN_TH });
    cacheLocalEntry('hello', { term: 'hello', gloss: 'hello', reading: 'helo' }, 'th-lesson', { pair: EN_TH });
    assert.equal(lookupHydrationAid('สวัสดี', TH_RTGS_AID, 'th-lesson', { pair: EN_TH }), 'sawatdi');
    // Latin word skipped because hydrate_script_pattern requires Thai characters
    assert.equal(lookupHydrationAid('hello', TH_RTGS_AID, 'th-lesson', { pair: EN_TH }), null);

    // Full DOM hydration for synthetic ruby aid
    const doc = {
      createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
      createElement: (tag) => ({
        tagName: tag.toUpperCase(),
        className: '',
        textContent: '',
        children: [],
        childNodes: [],
        appendChild(c) {
          this.childNodes.push(c);
          if (c.tagName) this.children.push(c);
          return c;
        },
        querySelector(sel) {
          return this.children.find((c) => c.tagName === sel.toUpperCase()) || null;
        },
      }),
    };
    const wordNode = doc.createElement('span');
    wordNode.className = 'w';
    wordNode.dataset = { word: 'สวัสดี' };
    wordNode.textContent = 'สวัสดี';
    wordNode.ownerDocument = doc;
    const prose = { ownerDocument: doc, querySelectorAll: () => [wordNode] };
    const hydrated = hydrateInlineRubyAidsForState(
      'th-lesson',
      { article: { slug: 'th-lesson' }, pair: EN_TH },
      { pair: EN_TH, prose, createRubyElement },
    );
    assert.equal(hydrated, 1);
    assert.equal(wordNode.querySelector('ruby')?.className, 'aid-rtgs');

    // Shell sync sets generic data-aid-inline and data-aid-ruby-target attributes
    const classSet = new Set();
    const bodyAttrs = new Map();
    const prevDocument = globalThis.document;
    globalThis.document = {
      documentElement: { dataset: {}, style: { setProperty() {} }, setAttribute() {} },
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
      syncShellPrefs({
        theme: 'paper',
        size: 18,
        readingMode: 'bilingual',
        glossMode: 'adaptive',
        readingAids: activeReadingAids(EN_HE),
        getReadingAidMode: () => 'adaptive',
      });
      assert.equal(bodyAttrs.get('data-aid-niqqud'), 'adaptive');
      assert.equal(bodyAttrs.get('data-aid-inline'), 'adaptive');
      assert.equal(classSet.has('aid-niqqud-adaptive'), true);
      assert.equal(classSet.has('has-ruby-active'), false);

      syncShellPrefs({
        theme: 'paper',
        size: 18,
        readingMode: 'bilingual',
        glossMode: 'adaptive',
        readingAids: activeReadingAids(EN_TH),
        getReadingAidMode: () => 'adaptive',
      });
      assert.equal(bodyAttrs.get('data-aid-rtgs'), 'adaptive');
      assert.equal(bodyAttrs.get('data-aid-ruby-target'), 'adaptive');
      assert.equal(bodyAttrs.has('data-aid-inline'), false);
      assert.equal(classSet.has('has-ruby-active'), true);
    } finally {
      globalThis.document = prevDocument;
    }

    // Generic CSS rules exist with zero hardcoded aid IDs
    const css = fs.readFileSync(path.join(ROOT, 'packages/ui/static/style.css'), 'utf8');
    assert.ok(css.includes('body[data-aid-inline="off"] .aid-inline .aid-inline-full'));
    assert.ok(css.includes('body[data-aid-ruby-target="adaptive"] .w.stage-mature ruby rt'));
    assert.equal(/body\.aid-(furigana|pinyin|hanja|tashkeel)-/.test(css), false);
  });
});

describe('Unspaced Southeast Asian script tokenization and selection counting', () => {
  const THAI_SAMPLE = 'ประเทศไทยมีวัฒนธรรมและอาหารที่หลากหลายน่าสนใจมาก';
  const LAO_SAMPLE = 'ພາສາລາວເປັນພາສາທີ່ສວຍງາມແລະມີປະຫວັດສາດຍາວນານ';
  const KHMER_SAMPLE = 'ភាសាខ្មែរមានប្រវត្តិសាស្ត្រយូរលង់និងវប្បធម៌';
  const MYANMAR_SAMPLE = 'မြန်မာဘာသာစကားသည်စကားလုံးများကြားတွင်နေရာလွတ်မရှိပါ';

  it('NON_SPACED_CHAR_RE and isNonSpacedProfile recognize Thai, Lao, Khmer, and Myanmar', () => {
    for (const sample of [THAI_SAMPLE, LAO_SAMPLE, KHMER_SAMPLE, MYANMAR_SAMPLE]) {
      assert.equal(NON_SPACED_CHAR_RE.test(sample), true);
    }
    assert.equal(isNonSpacedProfile({ script: 'thai' }), true);
    assert.equal(isNonSpacedProfile({ script: 'lao' }), true);
    assert.equal(isNonSpacedProfile({ script: 'khmer' }), true);
    assert.equal(isNonSpacedProfile({ script: 'myanmar' }), true);

    const thaiTokens = splitTargetTokens(THAI_SAMPLE, EN_TH).filter((t) => t.isWord);
    assert.ok(thaiTokens.length >= 8, `expected Thai to split into >=8 words, got ${thaiTokens.length}`);
  });

  it('countSelectionWords returns accurate counts via Intl.Segmenter and falls back when Intl.Segmenter is absent', () => {
    const thCount = countSelectionWords(THAI_SAMPLE);
    const loCount = countSelectionWords(LAO_SAMPLE);
    const kmCount = countSelectionWords(KHMER_SAMPLE);
    const myCount = countSelectionWords(MYANMAR_SAMPLE);
    assert.ok(thCount >= 8 && thCount <= 14, `unexpected Thai count: ${thCount}`);
    assert.ok(loCount >= 8 && loCount <= 14, `unexpected Lao count: ${loCount}`);
    assert.ok(kmCount >= 6 && kmCount <= 14, `unexpected Khmer count: ${kmCount}`);
    assert.ok(myCount >= 6 && myCount <= 14, `unexpected Myanmar count: ${myCount}`);

    // Mixed spaced + Southeast Asian unspaced token counts accurately
    const mixedThai = `Intro note: ${THAI_SAMPLE} end`;
    assert.equal(countSelectionWords(mixedThai), thCount + 3);

    // Fallback when Intl.Segmenter is unavailable
    const origSegmenter = Intl.Segmenter;
    try {
      Object.defineProperty(Intl, 'Segmenter', { value: undefined, configurable: true, writable: true });
      assert.ok(countSelectionWords(THAI_SAMPLE) >= 15);
      assert.ok(countSelectionWords(LAO_SAMPLE) >= 15);
      assert.ok(countSelectionWords(KHMER_SAMPLE) >= 15);
      assert.ok(countSelectionWords(MYANMAR_SAMPLE) >= 15);
    } finally {
      Object.defineProperty(Intl, 'Segmenter', { value: origSegmenter, configurable: true, writable: true });
    }
  });

  it('keeps ui/static/js/lib/text-utils.js and extension/vendor/text-utils.js byte-for-byte identical', () => {
    const uiBytes = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/lib/text-utils.js'));
    const extBytes = fs.readFileSync(path.join(ROOT, 'packages/extension/vendor/text-utils.js'));
    assert.equal(Buffer.compare(uiBytes, extBytes), 0);
  });
});
