import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import * as apiModule from '../../packages/ui/static/js/lib/api.js';
import {
  cacheLocalEntry,
  ensureGlossary,
  invalidateGlossary,
  localEntry,
  localIpa,
  preloadArticleGlossary,
} from '../../packages/ui/static/js/lib/glossary-cache.js';
import { hydrateLanguage } from '../../packages/ui/static/js/lib/language-state.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_PROFILE = { code: 'en', name: 'English', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const ES_PROFILE = { code: 'es', name: 'Spanish', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const FR_PROFILE = { code: 'fr', name: 'French', script: 'latin', direction: 'ltr', word_spaced: true, stopwords: [] };
const JA_PROFILE = { code: 'ja', name: 'Japanese', script: 'kana', direction: 'ltr', word_spaced: false, stopwords: [] };
const KO_PROFILE = { code: 'ko', name: 'Korean', script: 'hangul', direction: 'ltr', word_spaced: true, stopwords: [] };

const EN_ES = { id: 'en-es', base: EN_PROFILE, target: ES_PROFILE };
const EN_FR = { id: 'en-fr', base: EN_PROFILE, target: FR_PROFILE };
const EN_JA = { id: 'en-ja', base: EN_PROFILE, target: JA_PROFILE };
const EN_KO = { id: 'en-ko', base: EN_PROFILE, target: KO_PROFILE };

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

describe('lib/api.js transport isolation', () => {
  it('exports only formatErrorDetail, createApiClient, and api and matches extension vendor verbatim', () => {
    assert.deepEqual(
      Object.keys(apiModule).sort(),
      ['api', 'createApiClient', 'formatErrorDetail'],
    );
    const uiApi = fs.readFileSync(path.join(ROOT, 'packages/ui/static/js/lib/api.js'), 'utf8');
    const vendorApi = fs.readFileSync(path.join(ROOT, 'packages/extension/vendor/api.js'), 'utf8');
    assert.equal(vendorApi, uiApi);
    assert.equal(vendorApi.includes('location.hash'), false);
    assert.equal(vendorApi.includes('glossaryIndex'), false);
  });
});

describe('lib/glossary-cache.js foldForCompare normalization and cross-pair isolation', () => {
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    hydrateLanguage({
      active: 'en-es',
      pairs: [EN_ES, EN_FR, EN_JA, EN_KO],
      profiles: [EN_PROFILE, ES_PROFILE, FR_PROFILE, JA_PROFILE, KO_PROFILE],
    });
    invalidateGlossary();
  });

  afterEach(() => {
    invalidateGlossary();
    if (origFetch === undefined) delete globalThis.fetch;
    else globalThis.fetch = origFetch;
  });

  it('normalizes Latin, Japanese/CJK, and Hangul keys consistently with foldForCompare', async () => {
    // Latin: diacritics, casing, and surrounding whitespace fold to ASCII lowercase
    cacheLocalEntry(
      '  Mémoire ',
      { term: 'mémoire', gloss: 'memory', ipa: '/memwaʁ/' },
      'fr-story',
      { pair: EN_FR },
    );
    assert.equal(localEntry('memoire', 'fr-story', { pair: EN_FR })?.gloss, 'memory');
    assert.equal(localEntry('MÉMOIRE', 'fr-story', { pair: 'en-fr' })?.ipa, '/memwaʁ/');

    // Japanese / CJK: NFKC normalizes halfwidth katakana to fullwidth katakana
    cacheLocalEntry(
      'ガッコウ',
      { term: 'ガッコウ', gloss: 'school', reading: 'がっこう' },
      'ja-story',
      { pair: EN_JA },
    );
    assert.equal(localEntry('ｶﾞｯｺｳ', 'ja-story', { pair: EN_JA })?.gloss, 'school');
    assert.equal(localEntry('ガッコウ', 'ja-story', { pair: 'en-ja' })?.reading, 'がっこう');

    // Korean Hangul: NFKC matches both precomposed NFC and decomposed NFD input
    const nfdHangul = '도서관'.normalize('NFD');
    globalThis.fetch = async (url) => {
      if (String(url).includes('/api/glossary/article/ko-story')) {
        return mockJsonResponse({
          entries: {
            'w:도서관': [{ term: '도서관', gloss: 'library', hanja: '圖書館' }],
          },
          ipa: {
            'w:도서관': '/tosʌɡwan/',
            'w:memoire': '/memwaʁ/',
          },
        });
      }
      return mockJsonResponse({ entries: {} });
    };
    await preloadArticleGlossary('ko-story');
    assert.equal(localEntry('도서관', 'ko-story', { pair: EN_KO })?.hanja, '圖書館');
    assert.equal(localEntry(nfdHangul, 'ko-story', { pair: EN_KO })?.gloss, 'library');
    assert.equal(localIpa('도서관', 'ko-story', { pair: EN_KO }), '/tosʌɡwan/');
    assert.equal(localIpa(nfdHangul, 'ko-story', { pair: EN_KO }), '/tosʌɡwan/');
    assert.equal(localIpa('Mémoire', 'ko-story', { pair: EN_FR }), '/memwaʁ/');
    assert.equal(localIpa('   ', 'ko-story', { pair: EN_KO }), '');
  });

  it('enforces skipGlobalGlossary automatically for cross-pair reads and writes', async () => {
    globalThis.fetch = async (url) => {
      if (String(url) === '/api/glossary') {
        return mockJsonResponse({
          entries: {
            'w:sale': [{ term: 'sale', lemma: 'salir', gloss: 'he/she leaves', article: 'es-story' }],
          },
        });
      }
      return mockJsonResponse({ entries: {} });
    };
    await ensureGlossary();

    // Same-pair lookup uses global glossary.
    assert.equal(localEntry('sale', 'es-story', { pair: EN_ES })?.gloss, 'he/she leaves');
    assert.equal(localEntry('sale', 'es-story')?.gloss, 'he/she leaves');

    // Cross-pair lookup skips global glossary automatically when only { pair } is provided.
    assert.equal(localEntry('sale', 'fr-story', { pair: EN_FR }), null);
    assert.equal(localEntry('sale', 'fr-story', { pair: 'en-fr' }), null);

    // Explicit skipGlobalGlossary skips global glossary even for same pair.
    assert.equal(localEntry('sale', 'es-story', { pair: EN_ES, skipGlobalGlossary: true }), null);

    // Cross-pair cacheLocalEntry writes only to the article lexicon, never polluting global glossary.
    cacheLocalEntry(
      'sale',
      { term: 'sale', lemma: 'sale', gloss: 'dirty', ipa: '/sal/' },
      'fr-story',
      { pair: EN_FR },
    );
    assert.equal(localEntry('sale', 'fr-story', { pair: EN_FR })?.gloss, 'dirty');
    assert.equal(localEntry('sale', 'es-story', { pair: EN_ES })?.gloss, 'he/she leaves');
  });

  it('preserves existing lemma-own metadata and strips mismatched surface metadata in cacheLocalEntry', () => {
    cacheLocalEntry(
      'travail',
      { term: 'travail', lemma: 'travail', gloss: 'work', pos: 'noun', ipa: '/tʁavaj/', source: 'lexicon' },
      'fr-story',
      { pair: EN_FR },
    );

    // Caching an inflected form under the lemma key preserves pre-existing lemma-own IPA
    // and never leaks the inflected surface IPA or pronunciation_note.
    cacheLocalEntry(
      'travail',
      {
        term: 'travaux',
        lemma: 'travail',
        gloss: 'works',
        ipa: '/tʁavo/',
        pronunciation_note: 'irregular plural',
        source: 'your deck',
      },
      'fr-story',
      { pair: EN_FR },
    );

    const preserved = localEntry('travail', 'fr-story', { pair: EN_FR });
    assert.equal(preserved?.term, 'travail');
    assert.equal(preserved?.gloss, 'works');
    assert.equal(preserved?.pos, 'noun');
    assert.equal(preserved?.ipa, '/tʁavaj/');
    assert.equal(preserved?.pronunciation_note, undefined);
  });
});
