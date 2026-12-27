import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  cacheLocalEntry,
  ensureGlossary,
  invalidateGlossary,
  localEntry,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import { applySavedWordToProse, hydrateInlineIpaCues } from '../../packages/ui/static/js/views/reader.js';
import { syncShellPrefs } from '../../packages/ui/static/js/components/shell.js';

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

const FR_PROFILE = {
  code: 'fr',
  name: 'French',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  tts_locales: ['fr-FR'],
  tts_rate: 0.94,
  stopwords: ['le'],
  reading_aids: [
    { id: 'ipa', kind: 'phonetic', label: 'IPA', default_mode: 'off', modes: ['all', 'off'], lang: 'fr', role: 'target' },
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

const EN_FR = {
  id: 'en-fr',
  base: EN_PROFILE,
  target: FR_PROFILE,
  reading_aids: FR_PROFILE.reading_aids,
};
const EN_KO = {
  id: 'en-ko',
  base: EN_PROFILE,
  target: KO_PROFILE,
  reading_aids: KO_PROFILE.reading_aids,
};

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

describe('Wave 11A reading-aid hydration lifecycle', () => {
  const origFetch = globalThis.fetch;
  const origDocument = globalThis.document;

  beforeEach(() => {
    hydrateLanguage({
      active: 'en-fr',
      pairs: [EN_FR, EN_KO],
      profiles: [EN_PROFILE, FR_PROFILE, KO_PROFILE],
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

  it('ensureGlossary(slug) awaits both global glossary and preloadArticleGlossary(slug)', async () => {
    let resolveArticle;
    const articlePromise = new Promise((resolve) => {
      resolveArticle = resolve;
    });
    const calls = [];

    globalThis.fetch = async (url) => {
      calls.push(String(url));
      if (String(url).includes('/api/glossary/article/fr-rain')) {
        return articlePromise;
      }
      if (String(url).includes('/api/glossary')) {
        return mockJsonResponse({
          entries: {
            'w:bonjour': [{ term: 'bonjour', gloss: 'hello', ipa: '/bɔ̃ʒuʁ/' }],
          },
        });
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    };

    let finished = false;
    const pending = ensureGlossary('fr-rain').then((res) => {
      finished = true;
      return res;
    });

    await Promise.resolve();
    await Promise.resolve();
    assert.equal(finished, false, 'ensureGlossary must wait for article glossary preload');

    resolveArticle(mockJsonResponse({
      language_pair: 'en-fr',
      entries: {
        'w:memoire': [{ term: 'mémoire', gloss: 'memory', ipa: '/memwaʁ/' }],
      },
    }));

    await pending;
    assert.equal(finished, true);
    assert.ok(calls.some((u) => u.includes('/api/glossary/article/fr-rain')));
    const hit = localEntry('mémoire', 'fr-rain');
    assert.ok(hit);
    assert.equal(hit.ipa, '/memwaʁ/');
  });

  it('cacheLocalEntry + hydrateInlineIpaCues injects .ipa-cue into prose words', () => {
    const inserted = [];
    const wordEl = {
      dataset: { word: 'mémoire' },
      nextElementSibling: null,
      insertAdjacentElement(pos, el) {
        inserted.push({ pos, el });
      },
    };
    const proseEl = {
      querySelectorAll(sel) {
        if (sel === '.w') return [wordEl];
        return [];
      },
    };

    globalThis.document = {
      createElement(tag) {
        return {
          tagName: tag.toUpperCase(),
          className: '',
          textContent: '',
        };
      },
    };

    cacheLocalEntry(
      'mémoire',
      { term: 'mémoire', lemma: 'mémoire', gloss: 'memory', ipa: '/memwaʁ/', source: 'your deck' },
      'fr-rain',
      { pair: 'en-fr', activePair: 'en-fr' },
    );
    assert.equal(localEntry('mémoire', 'fr-rain')?.ipa, '/memwaʁ/');

    hydrateInlineIpaCues('fr-rain', { pair: EN_FR, prose: proseEl });
    assert.equal(inserted.length, 1);
    assert.equal(inserted[0].pos, 'afterend');
    assert.equal(inserted[0].el.className, 'ipa-cue');
    assert.equal(inserted[0].el.textContent, '/memwaʁ/');
  });

  it('applySavedWordToProse does not copy surface IPA/pronunciation_note/term onto a distinct lemma key', () => {
    const makeWordEl = (word) => {
      const inserted = [];
      const classes = new Set(['w']);
      const el = {
        dataset: { word },
        nextElementSibling: null,
        classList: {
          add(...cs) { cs.forEach((c) => classes.add(c)); },
          remove(...cs) { cs.forEach((c) => classes.delete(c)); },
          toggle(c, on) {
            if (on) classes.add(c);
            else classes.delete(c);
          },
          contains(c) { return classes.has(c); },
        },
        insertAdjacentElement(pos, cue) {
          inserted.push({ pos, el: cue });
          el.nextElementSibling = {
            ...cue,
            classList: { contains: (c) => c === cue.className },
          };
        },
        _inserted: inserted,
      };
      return el;
    };

    const travauxEl = makeWordEl('travaux');
    const travailEl = makeWordEl('travail');
    const proseEl = {
      querySelectorAll(sel) {
        if (sel === '.w') return [travauxEl, travailEl];
        return [];
      },
    };

    globalThis.document = {
      createElement(tag) {
        return {
          tagName: tag.toUpperCase(),
          className: '',
          textContent: '',
        };
      },
      querySelector() { return null; },
      querySelectorAll() { return []; },
    };

    const state = {
      pair: EN_FR,
      article: { slug: 'fr-rain' },
      saved: new Set(),
      knownStages: { lemmas: {}, stems: {}, dueLemmas: new Set(), dueStems: new Set() },
    };

    applySavedWordToProse(
      {
        term: 'travaux',
        lemma: 'travail',
        word: 'travaux',
        stage: 'new',
        entry: {
          term: 'travaux',
          lemma: 'travail',
          gloss: 'works, construction',
          pos: 'noun',
          ipa: '/tʁavo/',
          pronunciation_note: 'irregular plural -aux',
          source: 'your deck',
        },
      },
      { state, prose: proseEl },
    );

    const surfaceHit = localEntry('travaux', 'fr-rain', { pair: 'en-fr', activePair: 'en-fr' });
    const lemmaHit = localEntry('travail', 'fr-rain', { pair: 'en-fr', activePair: 'en-fr' });

    assert.equal(surfaceHit?.term, 'travaux');
    assert.equal(surfaceHit?.lemma, 'travail');
    assert.equal(surfaceHit?.ipa, '/tʁavo/');
    assert.equal(surfaceHit?.pronunciation_note, 'irregular plural -aux');

    assert.equal(lemmaHit?.term, 'travail');
    assert.equal(lemmaHit?.lemma, 'travail');
    assert.equal(lemmaHit?.gloss, 'works, construction');
    assert.equal(lemmaHit?.ipa, undefined, 'distinct lemma key must not inherit surface IPA');
    assert.equal(lemmaHit?.pronunciation_note, undefined, 'distinct lemma key must not inherit surface pronunciation_note');

    assert.equal(travauxEl._inserted.length, 1);
    assert.equal(travauxEl._inserted[0].el.textContent, '/tʁavo/');
    assert.equal(travailEl._inserted.length, 0, 'lemma word in prose must not receive inflected surface IPA cue');
  });

  it('applySavedWordToProse preserves existing lemma-own IPA when saving an inflected form', () => {
    cacheLocalEntry(
      'travail',
      { term: 'travail', lemma: 'travail', gloss: 'work', pos: 'noun', ipa: '/tʁavaj/', source: 'lexicon' },
      'fr-rain',
      { pair: 'en-fr', activePair: 'en-fr' },
    );

    const state = {
      pair: EN_FR,
      article: { slug: 'fr-rain' },
      saved: new Set(),
      knownStages: { lemmas: {}, stems: {}, dueLemmas: new Set(), dueStems: new Set() },
    };

    applySavedWordToProse(
      {
        term: 'travaux',
        lemma: 'travail',
        word: 'travaux',
        stage: 'new',
        entry: {
          term: 'travaux',
          lemma: 'travail',
          gloss: 'works',
          pos: 'noun',
          ipa: '/tʁavo/',
          source: 'your deck',
        },
      },
      { state, prose: { querySelectorAll: () => [] } },
    );

    const lemmaHit = localEntry('travail', 'fr-rain', { pair: 'en-fr', activePair: 'en-fr' });
    assert.equal(lemmaHit?.term, 'travail');
    assert.equal(lemmaHit?.ipa, '/tʁavaj/', 'pre-existing lemma IPA must be preserved, not overwritten by surface IPA');
  });

  it('cacheLocalEntry strips surface IPA/readings/term when called with a mismatched key', () => {
    cacheLocalEntry(
      'lire',
      {
        term: 'lisaient',
        lemma: 'lire',
        gloss: 'they were reading',
        ipa: '/lizɛ/',
        pronunciation_note: 'imperfect 3pl',
        reading: 'surface-reading',
        hanja: 'surface-hanja',
      },
      'fr-rain',
      { pair: 'en-fr', activePair: 'en-fr' },
    );

    const hit = localEntry('lire', 'fr-rain', { pair: 'en-fr', activePair: 'en-fr' });
    assert.equal(hit?.term, 'lire');
    assert.equal(hit?.ipa, undefined);
    assert.equal(hit?.pronunciation_note, undefined);
    assert.equal(hit?.reading, undefined);
    assert.equal(hit?.hanja, undefined);
  });

  it('syncShellPrefs toggles aid-hanja-adaptive cleanly on document.body', () => {
    const bodyClasses = new Set(['aid-hanja-all']);
    const docAttrs = {};
    globalThis.document = {
      documentElement: {
        dataset: docAttrs,
        setAttribute(k, v) { docAttrs[k] = v; },
        removeAttribute(k) { delete docAttrs[k]; },
        style: { setProperty() {} },
      },
      body: {
        classList: {
          add(...cs) { cs.forEach((c) => bodyClasses.add(c)); },
          remove(...cs) { cs.forEach((c) => bodyClasses.delete(c)); },
          toggle(c, on) {
            if (on) bodyClasses.add(c);
            else bodyClasses.delete(c);
          },
        },
        style: { setProperty() {} },
      },
      querySelector() { return null; },
      querySelectorAll() { return []; },
    };

    syncShellPrefs({
      theme: 'light',
      size: 18,
      readingMode: 'bilingual',
      glossMode: 'adaptive',
      readingAids: KO_PROFILE.reading_aids,
      getReadingAidMode: (aid) => (aid.id === 'hanja' ? 'adaptive' : 'off'),
    });
    assert.equal(bodyClasses.has('aid-hanja-adaptive'), true);
    assert.equal(bodyClasses.has('aid-hanja-all'), false);
    assert.equal(bodyClasses.has('has-ruby-active'), true);

    syncShellPrefs({
      theme: 'light',
      size: 18,
      readingMode: 'bilingual',
      glossMode: 'adaptive',
      readingAids: KO_PROFILE.reading_aids,
      getReadingAidMode: () => 'off',
    });
    assert.equal(bodyClasses.has('aid-hanja-adaptive'), false);
    assert.equal(bodyClasses.has('aid-hanja-off'), true);
    assert.equal(bodyClasses.has('has-ruby-active'), false);
  });
});
