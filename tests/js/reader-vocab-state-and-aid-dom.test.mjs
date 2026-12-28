import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  STAGE_RANK,
  focusSaveButtonState,
  isFocusTermSaved,
  isSpanMature,
  normalizeKnownStages,
  promoteStage,
  wordMastery,
} from '../../packages/ui/static/js/views/reader/vocab-state.js';
import {
  buildRubyHtml,
  createRubyElement,
  hasExistingRubyChild,
  splitTrailingOkurigana,
} from '../../packages/ui/static/js/views/reader/aid-dom.js';
import {
  dismissAllAidPeeks,
  hasHiddenAdaptiveRuby,
  hydrateInlineIpaCuesForState,
  hydrateInlineRubyAidsForState,
  rubyKindForElement,
  setAidPeek,
  toggleAidPeek,
} from '../../packages/ui/static/js/views/reader/aid-hydration.js';
import {
  ADAPTIVE_GLOSS_TITLE,
  adaptiveGlossTriggerAttrString,
  adaptiveGlossTriggerAttrs,
  applyAdaptiveGlossTrigger,
} from '../../packages/ui/static/js/components/adaptive-prose.js';
import {
  STAGE_RANK as REEXPORTED_STAGE_RANK,
  focusSaveButtonState as reexportedFocusSaveButtonState,
  hydrateInlineIpaCuesForState as reexportedHydrateInlineIpaCuesForState,
  hydrateInlineRubyAidsForState as reexportedHydrateInlineRubyAidsForState,
  isFocusTermSaved as reexportedIsFocusTermSaved,
  isSpanMature as reexportedIsSpanMature,
  normalizeKnownStages as reexportedNormalizeKnownStages,
  promoteStage as reexportedPromoteStage,
  saveWordToDeck,
  splitTrailingOkurigana as reexportedSplitTrailingOkurigana,
  wordMastery as reexportedWordMastery,
} from '../../packages/ui/static/js/views/reader/vocab-actions.js';
import {
  buildRubyHtml as reexportedBuildRubyHtml,
  createRubyElement as reexportedCreateRubyElement,
} from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import { extractRelativeImports } from './module-graph.test.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_ES_PAIR = {
  id: 'en-es',
  base: { code: 'en', name: 'English', script: 'latin', word_spaced: true },
  target: {
    code: 'es',
    name: 'Spanish',
    script: 'latin',
    word_spaced: true,
    min_word_length: 3,
    min_stem_length: 3,
    stopwords: ['el', 'la', 'de', 'y'],
    stem_rules: {
      min_stem: 3,
      suffixes: ['ando', 'iendo', 'ar', 'er', 'ir', 'es', 's'],
    },
  },
};

function makeFakeDoc({ withTextNode = true } = {}) {
  const createEl = (tag) => {
    const el = {
      tagName: tag.toUpperCase(),
      className: '',
      textContent: '',
      childNodes: [],
      children: [],
      appendChild(child) {
        this.childNodes.push(child);
        if (child.tagName) this.children.push(child);
        return child;
      },
    };
    return el;
  };
  const doc = { createElement: createEl };
  if (withTextNode) {
    doc.createTextNode = (text) => ({ nodeType: 3, textContent: String(text) });
  }
  return doc;
}

describe('views/reader/vocab-state.js pure mastery predicates', () => {
  it('normalizes known stages and preserves backward-compatible re-exports from vocab-actions.js', () => {
    assert.deepEqual(STAGE_RANK, { new: 0, learning: 1, young: 2, mature: 3 });
    assert.equal(REEXPORTED_STAGE_RANK, STAGE_RANK);
    assert.equal(reexportedNormalizeKnownStages, normalizeKnownStages);
    assert.equal(reexportedWordMastery, wordMastery);
    assert.equal(reexportedIsSpanMature, isSpanMature);
    assert.equal(reexportedIsFocusTermSaved, isFocusTermSaved);
    assert.equal(reexportedPromoteStage, promoteStage);
    assert.equal(reexportedFocusSaveButtonState, focusSaveButtonState);

    const normalized = normalizeKnownStages({
      lemmas: { casa: 'mature' },
      stems: { habl: 'young' },
      due_lemmas: ['casa'],
      due_stems: ['habl'],
    });
    assert.deepEqual(normalized.lemmas, { casa: 'mature' });
    assert.deepEqual(normalized.stems, { habl: 'young' });
    assert.equal(normalized.dueLemmas.has('casa'), true);
    assert.equal(normalized.dueStems.has('habl'), true);

    const empty = normalizeKnownStages(null);
    assert.deepEqual(empty.lemmas, {});
    assert.equal(empty.dueLemmas.size, 0);
  });

  it('evaluates wordMastery, isSpanMature, isFocusTermSaved, promoteStage, and focusSaveButtonState', () => {
    const stages = normalizeKnownStages({
      lemmas: { casa: 'mature', hablar: 'learning' },
      stems: { habl: 'young' },
      due_lemmas: ['casa'],
    });
    const saved = new Set(['libro']);

    assert.deepEqual(wordMastery('', stages, saved, EN_ES_PAIR), { stage: null, due: false });
    assert.deepEqual(wordMastery('casa', stages, saved, EN_ES_PAIR), { stage: 'mature', due: true });
    assert.deepEqual(wordMastery('hablando', stages, saved, EN_ES_PAIR), { stage: 'young', due: false });
    assert.deepEqual(wordMastery('Libro', stages, saved, EN_ES_PAIR), { stage: 'new', due: false });
    assert.deepEqual(wordMastery('desconocido', stages, saved, EN_ES_PAIR), { stage: null, due: false });

    assert.equal(isSpanMature('la casa', stages, saved, EN_ES_PAIR), true);
    assert.equal(isSpanMature('el de', stages, saved, EN_ES_PAIR), false);
    assert.equal(isSpanMature('casa y libro', stages, saved, EN_ES_PAIR), false);

    assert.equal(isFocusTermSaved('', stages, saved, EN_ES_PAIR), false);
    assert.equal(isFocusTermSaved('Libro', stages, saved, EN_ES_PAIR), true);
    assert.equal(isFocusTermSaved('hablando', stages, saved, EN_ES_PAIR), true);
    assert.equal(isFocusTermSaved('nuevo', stages, saved, EN_ES_PAIR), false);

    const stageMap = { casa: 'learning' };
    assert.deepEqual(promoteStage(stageMap, '', 'mature'), { changed: false, crossedMature: false });
    assert.deepEqual(promoteStage(stageMap, 'casa', 'new'), { changed: false, crossedMature: false });
    assert.deepEqual(promoteStage(stageMap, 'casa', 'mature'), { changed: true, crossedMature: true });
    assert.equal(stageMap.casa, 'mature');

    assert.deepEqual(focusSaveButtonState('casa', true), {
      text: 'Saved',
      title: 'Saved in your deck',
      ariaLabel: 'Saved casa in your deck',
      disabled: true,
    });
    assert.deepEqual(focusSaveButtonState('', false), {
      text: 'Save',
      title: 'Save to your deck',
      ariaLabel: 'Save to your deck',
      disabled: false,
    });
  });
});

describe('views/reader/aid-dom.js shared ruby DOM helpers', () => {
  it('builds escaped ruby HTML and preserves prose-renderer.js re-exports', () => {
    assert.equal(reexportedBuildRubyHtml, buildRubyHtml);
    assert.equal(reexportedCreateRubyElement, createRubyElement);

    assert.equal(
      buildRubyHtml('経済', 'けいざい', 'furigana'),
      '<ruby class="aid-furigana">経済<rp>(</rp><rt class="reading-aid">けいざい</rt><rp>)</rp></ruby>',
    );
    assert.equal(
      buildRubyHtml('<a>', '<rt>', '', ' data-aid-base="x"'),
      '<ruby class="aid-ruby" data-aid-base="x">&lt;a&gt;<rp>(</rp><rt class="reading-aid">&lt;rt&gt;</rt><rp>)</rp></ruby>',
    );
  });

  it('creates ruby elements with or without createTextNode and detects existing ruby children', () => {
    assert.equal(createRubyElement('漢字', 'かんじ', 'furigana', null), null);

    const doc = makeFakeDoc({ withTextNode: true });
    const ruby = createRubyElement('漢字', 'かんじ', 'furigana', doc);
    assert.equal(ruby.tagName, 'RUBY');
    assert.equal(ruby.className, 'aid-furigana');
    assert.equal(ruby.childNodes.length, 4);
    assert.equal(ruby.childNodes[0].textContent, '漢字');
    assert.equal(ruby.childNodes[2].tagName, 'RT');
    assert.equal(ruby.childNodes[2].className, 'reading-aid');
    assert.equal(ruby.childNodes[2].textContent, 'かんじ');

    const fallbackDoc = makeFakeDoc({ withTextNode: false });
    const fallbackRuby = createRubyElement('漢', 'かん', '', fallbackDoc);
    assert.equal(fallbackRuby.className, 'aid-ruby');
    assert.equal(fallbackRuby.textContent, '漢');
    assert.equal(fallbackRuby.childNodes.length, 3);

    assert.equal(hasExistingRubyChild(null), false);
    assert.equal(hasExistingRubyChild({ querySelector: (sel) => (sel === 'ruby' ? {} : null) }), true);
    assert.equal(hasExistingRubyChild({ children: [{ tagName: 'span' }, { tagName: 'ruby' }] }), true);
    assert.equal(hasExistingRubyChild({ childNodes: [{ tagName: 'span' }] }), false);

    assert.equal(reexportedSplitTrailingOkurigana, splitTrailingOkurigana);
    assert.equal(reexportedHydrateInlineIpaCuesForState, hydrateInlineIpaCuesForState);
    assert.equal(reexportedHydrateInlineRubyAidsForState, hydrateInlineRubyAidsForState);
    assert.deepEqual(splitTrailingOkurigana('食べる', 'たべる'), {
      rubyBase: '食',
      rubyAid: 'た',
      trailingKana: 'べる',
    });
  });
});

describe('views/reader/aid-hydration.js aid-peek helpers', () => {
  it('toggles, sets, and dismisses peek states and resolves ruby kinds', () => {
    const makePeekEl = (initialClasses = [], dataset = {}, hasAriaExpanded = true) => {
      const classes = new Set(initialClasses);
      const attrs = new Map(hasAriaExpanded ? [['aria-expanded', 'false']] : []);
      return {
        dataset,
        classList: {
          contains: (c) => classes.has(c),
          toggle: (c, force) => {
            const next = force === undefined ? !classes.has(c) : Boolean(force);
            if (next) classes.add(c); else classes.delete(c);
            return next;
          },
          [Symbol.iterator]: () => classes[Symbol.iterator](),
        },
        hasAttribute: (k) => attrs.has(k),
        getAttribute: (k) => attrs.get(k) ?? null,
        setAttribute: (k, v) => attrs.set(k, String(v)),
      };
    };

    assert.equal(setAidPeek(null, true), false);
    assert.equal(toggleAidPeek(null), false);
    assert.equal(dismissAllAidPeeks(null), false);
    assert.equal(rubyKindForElement(null), '');

    const glossEl = makePeekEl(['gloss', 'gloss-known']);
    assert.equal(toggleAidPeek(glossEl), true);
    assert.equal(glossEl.classList.contains('aid-peek'), true);
    assert.equal(glossEl.classList.contains('gloss-peek'), true);
    assert.equal(glossEl.getAttribute('aria-expanded'), 'true');

    const rubyEl = makePeekEl(['aid-furigana']);
    assert.equal(rubyKindForElement(rubyEl), 'furigana');
    assert.equal(rubyKindForElement({ dataset: { aidKind: 'pinyin' } }), 'pinyin');
    assert.equal(setAidPeek(rubyEl, true), true);

    const prose = {
      querySelectorAll: () => [glossEl, rubyEl],
    };
    assert.equal(dismissAllAidPeeks(prose, { except: rubyEl }), true);
    assert.equal(glossEl.classList.contains('aid-peek'), false);
    assert.equal(glossEl.classList.contains('gloss-peek'), false);
    assert.equal(rubyEl.classList.contains('aid-peek'), true);

    const origDocument = globalThis.document;
    globalThis.document = {
      body: {
        classList: {
          contains: (c) => c === 'aid-furigana-adaptive' || c === 'aid-tashkeel-adaptive',
        },
      },
    };
    try {
      const matureRubyWord = makePeekEl(['w', 'stage-mature']);
      matureRubyWord.querySelector = (sel) => (sel === 'ruby' ? rubyEl : null);
      assert.equal(hasHiddenAdaptiveRuby(matureRubyWord), true);

      const inlineTashkeelWord = makePeekEl(['w', 'stage-mature'], { aidKind: 'tashkeel' });
      assert.equal(hasHiddenAdaptiveRuby(inlineTashkeelWord), true);

      setAidPeek(inlineTashkeelWord, true);
      assert.equal(hasHiddenAdaptiveRuby(inlineTashkeelWord), false);
      assert.equal(hasHiddenAdaptiveRuby(makePeekEl(['w'])), false);
    } finally {
      globalThis.document = origDocument;
    }
  });
});

describe('components/adaptive-prose.js centralized adaptive gloss ARIA helpers', () => {
  it('builds consistent attributes and toggles DOM attributes and peek classes', () => {
    assert.deepEqual(adaptiveGlossTriggerAttrs('casa', false), {
      tabindex: '0',
      role: 'button',
      'aria-expanded': 'false',
      'aria-label': 'Toggle gloss for casa',
      title: ADAPTIVE_GLOSS_TITLE,
    });
    assert.equal(adaptiveGlossTriggerAttrs('', true)['aria-label'], 'Toggle gloss');
    assert.equal(adaptiveGlossTriggerAttrs('', true)['aria-expanded'], 'true');

    const attrStr = adaptiveGlossTriggerAttrString('el "sol"', false);
    assert.ok(attrStr.includes('tabindex="0"'));
    assert.ok(attrStr.includes('role="button"'));
    assert.ok(attrStr.includes('aria-expanded="false"'));
    assert.ok(attrStr.includes('aria-label="Toggle gloss for el &quot;sol&quot;"'));
    assert.ok(attrStr.includes(`title="${ADAPTIVE_GLOSS_TITLE}"`));

    const attrs = new Map();
    const classes = new Set(['gloss', 'gloss-known', 'gloss-peek', 'aid-peek']);
    const el = {
      dataset: { glossWord: 'casa' },
      classList: {
        contains: (c) => classes.has(c),
        remove: (c) => classes.delete(c),
      },
      setAttribute: (k, v) => attrs.set(k, String(v)),
      getAttribute: (k) => attrs.get(k) ?? null,
      removeAttribute: (k) => attrs.delete(k),
    };

    applyAdaptiveGlossTrigger(el, true, 'casa');
    assert.equal(attrs.get('role'), 'button');
    assert.equal(attrs.get('tabindex'), '0');
    assert.equal(attrs.get('aria-expanded'), 'true');
    assert.equal(attrs.get('aria-label'), 'Toggle gloss for casa');
    assert.equal(attrs.get('title'), ADAPTIVE_GLOSS_TITLE);

    applyAdaptiveGlossTrigger(el, false);
    assert.equal(attrs.size, 0);
    assert.equal(classes.has('gloss-peek'), false);
    assert.equal(classes.has('aid-peek'), false);
  });
});

describe('views/reader/vocab-actions.js consolidated saveWordToDeck', () => {
  it('posts /api/word/save, invokes callbacks on success, and reports errors cleanly on failure', async () => {
    const origFetch = globalThis.fetch;
    const origWindow = globalThis.window;
    const origDocument = globalThis.document;
    const calls = [];
    const applied = [];
    const savedResults = [];
    const events = [];

    globalThis.window = {
      dispatchEvent: (ev) => events.push(ev),
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    globalThis.document = {
      querySelector: () => null,
      querySelectorAll: () => [],
      getElementById: () => null,
    };

    try {
      const jsonResp = (data, ok = true, status = 200) => ({
        ok,
        status,
        statusText: ok ? 'OK' : 'Server Error',
        headers: { get: () => 'application/json' },
        json: async () => data,
        text: async () => JSON.stringify(data),
      });
      globalThis.fetch = async (url, init = {}) => {
        calls.push({ url, method: init.method, body: init.body ? JSON.parse(init.body) : null });
        if (url === '/api/word/save') {
          return jsonResp({ total: 12 });
        }
        return jsonResp({ due: 0, new_ready: 0 });
      };

      const res = await saveWordToDeck(
        { term: 'casa', gloss: 'house', article_slug: 'demo' },
        {
          onApplied: (detail) => applied.push(detail),
          onSaved: (result, detail) => savedResults.push({ result, detail }),
          formatToast: (result) => `Saved “casa”. Total: ${result.total}`,
        },
      );
      assert.equal(res.saved, true);
      assert.equal(res.result.total, 12);
      assert.equal(calls[0].url, '/api/word/save');
      assert.deepEqual(calls[0].body, { term: 'casa', gloss: 'house', article_slug: 'demo' });
      assert.equal(applied.length, 1);
      assert.equal(applied[0].term, 'casa');
      assert.equal(savedResults.length, 1);
      assert.deepEqual(events.map((ev) => ev.type), ['diglota:word-saved', 'diglota:vocab-changed']);

      globalThis.fetch = async () => ({
        ok: false,
        status: 500,
        statusText: 'Server Error',
        json: async () => ({ detail: 'Save failed' }),
      });
      const failed = await saveWordToDeck({ term: 'error' });
      assert.equal(failed.saved, false);
      assert.ok(failed.error instanceof Error);
    } finally {
      globalThis.fetch = origFetch;
      globalThis.window = origWindow;
      globalThis.document = origDocument;
    }
  });
});

describe('Reader layer architecture invariants', () => {
  it('breaks prose-renderer.js -> vocab-actions.js and removes defaultCreateRubyElement', () => {
    const proseRendererSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/views/reader/prose-renderer.js'),
      'utf8',
    );
    const vocabActionsSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/views/reader/vocab-actions.js'),
      'utf8',
    );
    const readerSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/views/reader.js'),
      'utf8',
    );
    const aidDomSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/views/reader/aid-dom.js'),
      'utf8',
    );
    const aidHydrationSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/views/reader/aid-hydration.js'),
      'utf8',
    );
    const shellSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/components/shell.js'),
      'utf8',
    );

    const proseImports = extractRelativeImports(proseRendererSrc);
    assert.equal(
      proseImports.some((spec) => spec.includes('vocab-actions')),
      false,
      `prose-renderer.js must not import from vocab-actions.js, found: ${proseImports.join(', ')}`,
    );
    assert.equal(proseImports.includes('./vocab-state.js'), true);
    assert.equal(proseImports.includes('./aid-dom.js'), true);
    assert.equal(proseImports.includes('../../components/adaptive-prose.js'), true);

    const aidDomImports = extractRelativeImports(aidDomSrc);
    assert.equal(
      aidDomImports.every((spec) => spec.includes('/lib/')),
      true,
      `aid-dom.js must only import from lib/, found: ${aidDomImports.join(', ')}`,
    );

    assert.equal(vocabActionsSrc.includes('defaultCreateRubyElement'), false);
    assert.equal(vocabActionsSrc.includes('collectUnannotatedTextNodes'), false);
    assert.equal(aidHydrationSrc.includes('export function hydrateInlineRubyAidsForState'), true);
    assert.equal(readerSrc.includes('renderPhraseBdi'), false);

    const readerImports = extractRelativeImports(readerSrc);
    assert.equal(readerImports.includes('./reader/aid-hydration.js'), true);
    assert.equal(readerImports.includes('../components/adaptive-prose.js'), true);

    const shellImports = extractRelativeImports(shellSrc);
    assert.equal(
      shellImports.some((spec) => spec.includes('views/')),
      false,
      `components/shell.js must not import from views/, found: ${shellImports.join(', ')}`,
    );
    assert.equal(shellSrc.includes('#prose'), false, 'components/shell.js must not query #prose directly');
    assert.ok(shellSrc.split('\n').length < 300, `components/shell.js must stay <300 lines, got ${shellSrc.split('\n').length}`);

    const match = readerSrc.match(/export async function viewReader\b[\s\S]*?\n\}/);
    assert.ok(match, 'viewReader function must exist');
    const lineCount = match[0].split('\n').length;
    assert.ok(lineCount < 60, `viewReader must be <60 lines, got ${lineCount}`);
  });
});
