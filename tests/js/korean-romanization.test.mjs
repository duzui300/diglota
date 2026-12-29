import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { activeReadingAids } from '../../packages/ui/static/js/lib/language-reading-aids.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { cacheLocalEntry, invalidateGlossary } from '../../packages/ui/static/js/lib/glossary-cache.js';
import { mdInline, resolveReadingAidKind, resolveRubyAidKind } from '../../packages/ui/static/js/lib/markdown.js';
import { createRubyElement, renderAnnotatedText } from '../../packages/ui/static/js/views/reader/prose-renderer.js';
import { hydrateInlineRubyAidsForState, lookupHydrationAid } from '../../packages/ui/static/js/views/reader/aid-hydration.js';
import { syncShellPrefs } from '../../packages/ui/static/js/components/shell.js';

const EN_PROFILE = {
  code: 'en',
  name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  reading_aids: [],
};

const KO_ROMANIZATION_AID = {
  id: 'romanization',
  label: 'Romanization',
  kind: 'ruby',
  default_mode: 'off',
  applies_to: 'both',
  modes: ['adaptive', 'all', 'off'],
  card_field: 'reading',
  card_label: 'Romanization',
  card_placeholder: 'Revised Romanization (e.g. hangugeo)',
  card_lang: 'ko-Latn',
  hydrate_script_pattern: '[\\uac00-\\ud7af]',
  aid_script_pattern: '[A-Za-z]',
  base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
};

const KO_HANJA_AID = {
  id: 'hanja',
  label: 'Hanja',
  kind: 'ruby',
  default_mode: 'off',
  applies_to: 'both',
  modes: ['adaptive', 'all', 'off'],
  card_field: 'hanja',
  card_label: 'Hanja',
  card_placeholder: 'Sino-Korean hanja (e.g. 經濟)',
  card_lang: 'zh-Hant',
  hydrate_script_pattern: '[\\uac00-\\ud7af]',
  aid_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]',
  base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
};

const KO_PROFILE = {
  code: 'ko',
  name: 'Korean',
  script: 'hangul',
  direction: 'ltr',
  word_spaced: true,
  word_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]+',
  reading_aids: [KO_ROMANIZATION_AID, KO_HANJA_AID],
};

const EN_KO = {
  id: 'en-ko',
  base: EN_PROFILE,
  target: KO_PROFILE,
  reading_aids: [
    { ...KO_ROMANIZATION_AID, lang: 'ko', role: 'target' },
    { ...KO_HANJA_AID, lang: 'ko', role: 'target' },
  ],
};

const KO_EN = {
  id: 'ko-en',
  base: KO_PROFILE,
  target: EN_PROFILE,
  reading_aids: [
    { ...KO_ROMANIZATION_AID, lang: 'ko', role: 'base' },
    { ...KO_HANJA_AID, lang: 'ko', role: 'base' },
  ],
};

function makeFakeDoc() {
  const createEl = (tag) => {
    const node = {
      nodeType: 1,
      tagName: tag.toUpperCase(),
      className: '',
      textContent: '',
      dataset: {},
      children: [],
      childNodes: [],
      parentNode: null,
      ownerDocument: null,
      setAttribute(k, v) {
        if (k.startsWith('data-')) this.dataset[k.slice(5)] = v;
      },
      appendChild(c) {
        c.parentNode = this;
        this.childNodes.push(c);
        if (c.tagName) this.children.push(c);
        return c;
      },
      insertBefore(newNode, refNode) {
        newNode.parentNode = this;
        const idx = this.childNodes.indexOf(refNode);
        if (idx >= 0) this.childNodes.splice(idx, 0, newNode);
        else this.childNodes.push(newNode);
        if (newNode.tagName) this.children.push(newNode);
        return newNode;
      },
      removeChild(child) {
        const idx = this.childNodes.indexOf(child);
        if (idx >= 0) this.childNodes.splice(idx, 1);
        const cIdx = this.children.indexOf(child);
        if (cIdx >= 0) this.children.splice(cIdx, 1);
        child.parentNode = null;
        return child;
      },
      querySelector(sel) {
        return this.children.find((c) => c.tagName === sel.toUpperCase()) || null;
      },
    };
    return node;
  };
  const doc = {
    createTextNode: (t) => ({ nodeType: 3, textContent: String(t), parentNode: null, ownerDocument: null }),
    createElement: (tag) => {
      const el = createEl(tag);
      el.ownerDocument = doc;
      return el;
    },
  };
  return doc;
}

describe('Korean Revised Romanization declarative reading aid', () => {
  it('distinguishes romanization vs hanja in markdown and annotated prose without hardcoded aid IDs', () => {
    assert.equal(resolveRubyAidKind('한국어', 'hangugeo', EN_KO), 'romanization');
    assert.equal(resolveRubyAidKind('경제', '經濟', EN_KO), 'hanja');
    assert.equal(resolveReadingAidKind('hangugeo', EN_KO), 'romanization');

    assert.ok(mdInline('{한국어|hangugeo}', EN_KO).includes('<ruby class="aid-romanization">한국어<rp>(</rp><rt class="reading-aid">hangugeo</rt><rp>)</rp></ruby>'));
    assert.ok(mdInline('{경제|經濟}', EN_KO).includes('<ruby class="aid-hanja">경제<rp>(</rp><rt class="reading-aid">經濟</rt><rp>)</rp></ruby>'));

    const annotatedHanjaHtml = renderAnnotatedText('경제', [{ start: 0, end: 2, aid: '經濟' }], {
      isTarget: true,
      lang: 'ko',
      knownStages: null,
      savedSet: null,
      pair: EN_KO,
    });
    assert.ok(annotatedHanjaHtml.includes('<ruby class="aid-hanja">경제<rp>(</rp><rt class="reading-aid">經濟</rt><rp>)</rp></ruby>'));

    const annotatedRomHtml = renderAnnotatedText('한국어', [{ start: 0, end: 3, aid: 'hangugeo' }], {
      isTarget: true,
      lang: 'ko',
      knownStages: null,
      savedSet: null,
      pair: EN_KO,
    });
    assert.ok(annotatedRomHtml.includes('<ruby class="aid-romanization">한국어<rp>(</rp><rt class="reading-aid">hangugeo</rt><rp>)</rp></ruby>'));
  });

  it('hydrates Korean Revised Romanization on target prose (en-ko) and base prose (ko-en)', () => {
    hydrateLanguage({ active: EN_KO, pairs: [EN_KO, KO_EN], profiles: [EN_PROFILE, KO_PROFILE] });
    invalidateGlossary();
    cacheLocalEntry('한국어', { term: '한국어', gloss: 'Korean language', reading: 'hangugeo' }, 'ko-lesson', { pair: EN_KO });

    assert.equal(lookupHydrationAid('한국어', KO_ROMANIZATION_AID, 'ko-lesson', { pair: EN_KO }), 'hangugeo');
    assert.equal(lookupHydrationAid('Seoul', KO_ROMANIZATION_AID, 'ko-lesson', { pair: EN_KO }), null);

    // Target prose hydration (en-ko)
    const doc = makeFakeDoc();
    const wordNode = doc.createElement('span');
    wordNode.className = 'w';
    wordNode.dataset = { word: '한국어' };
    wordNode.textContent = '한국어';
    const prose = {
      ownerDocument: doc,
      querySelectorAll: (sel) => (sel === '.w' ? [wordNode] : []),
    };
    const targetHydrated = hydrateInlineRubyAidsForState(
      'ko-lesson',
      { article: { slug: 'ko-lesson' }, pair: EN_KO },
      { pair: EN_KO, prose, createRubyElement },
    );
    assert.equal(targetHydrated, 1);
    assert.equal(wordNode.querySelector('ruby')?.className, 'aid-romanization');

    // Base prose hydration (ko-en)
    const reversePair = { ...KO_EN, id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE };
    cacheLocalEntry(
      '도서관에',
      { term: '도서관에', gloss: '', source: 'phonetics', reading: 'doseogwane' },
      'ko-en-lesson',
      { pair: reversePair, role: 'base' },
    );
    const baseDoc = makeFakeDoc();
    const baseSpan = baseDoc.createElement('span');
    baseSpan.className = 'en';
    const textNode = baseDoc.createTextNode('도서관에 갑니다.');
    textNode.ownerDocument = baseDoc;
    baseSpan.appendChild(textNode);
    const baseProse = {
      ownerDocument: baseDoc,
      querySelectorAll: (sel) => (sel === '.en' ? [baseSpan] : []),
    };
    const baseHydrated = hydrateInlineRubyAidsForState(
      'ko-en-lesson',
      { article: { slug: 'ko-en-lesson' }, pair: KO_EN },
      { pair: KO_EN, prose: baseProse, createRubyElement },
    );
    assert.equal(baseHydrated, 1);
    const baseRuby = baseSpan.children.find((c) => c.tagName === 'RUBY');
    assert.equal(baseRuby?.className, 'aid-romanization');
  });

  it('syncs shell body attributes for Korean romanization modes (off / adaptive / all)', () => {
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
      assert.equal(bodyAttrs.get('data-aid-ruby-target'), 'all');
      assert.equal(classSet.has('aid-romanization-all'), true);
      assert.equal(classSet.has('has-ruby-active'), true);

      syncShellPrefs({
        theme: 'paper',
        size: 18,
        readingMode: 'bilingual',
        glossMode: 'adaptive',
        readingAids: aids,
        getReadingAidMode: () => 'off',
      });
      assert.equal(bodyAttrs.get('data-aid-romanization'), 'off');
      assert.equal(bodyAttrs.get('data-aid-ruby-target'), 'off');
      assert.equal(classSet.has('has-ruby-active'), false);
    } finally {
      globalThis.document = prevDocument;
    }
  });
});
