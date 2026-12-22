import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  cacheLocalEntry,
  ensureGlossary,
  invalidateGlossary,
  localEntry,
} from '../../packages/ui/static/js/lib/api.js';
import { hydrateInlineIpaCues } from '../../packages/ui/static/js/views/reader.js';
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
