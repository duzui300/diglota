import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  buildAllSupportedPairs,
  clonePair,
  findSupportedPairById,
  lookupLanguagePair,
  mergeProfile,
  pairLabel,
} from '../../packages/ui/static/js/lib/language-catalog.js';
import {
  activeReadingAids,
  isRegisteredReadingAid,
  registeredReadingAidIds,
  registeredReadingAids,
} from '../../packages/ui/static/js/lib/language-reading-aids.js';
import {
  accentChars,
  baseTextAttrs,
  contextTextAttrs,
  proseDirection,
  readingTextAttrs,
  setContextTextAttrs,
  setTargetLang,
  targetDirAttr,
  targetLangAttr,
  targetTextAttrs,
  wrapBdi,
} from '../../packages/ui/static/js/lib/language-bidi.js';
import {
  ensureLanguagePairDetails,
  getAvailablePairs,
  getLanguagePair,
  hasFullLanguagePairMetadata,
  hydrateLanguage,
  loadLanguagePair,
  resetFullProfileCache,
  resolveLanguagePair,
  setLanguagePair,
} from '../../packages/ui/static/js/lib/language-state.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const LIB_DIR = path.resolve(__dirname, '../../packages/ui/static/js/lib');

const EN = { code: 'en', name: 'English', direction: 'ltr', tts_locales: ['en-US'] };
const FR = { code: 'fr', name: 'French', direction: 'ltr', accent_chars: 'éÉèçœ', tts_locales: ['fr-FR'] };
const AR = { code: 'ar', name: 'Arabic', direction: 'rtl', accent_chars: '', tts_locales: ['ar-SA'] };
const JA = {
  code: 'ja',
  name: 'Japanese',
  direction: 'ltr',
  reading_aids: [
    { id: 'furigana', kind: 'ruby', label: 'Furigana', default_mode: 'adaptive', applies_to: 'target', modes: ['off', 'adaptive', 'all'] },
  ],
};

describe('language-state decomposition invariants', () => {
  it('keeps language-state and all three extracted modules under 260 lines with zero dom.js import in language-state.js', () => {
    for (const file of ['language-state.js', 'language-catalog.js', 'language-reading-aids.js', 'language-bidi.js']) {
      const src = fs.readFileSync(path.join(LIB_DIR, file), 'utf8');
      const lines = src.split('\n').length;
      assert.ok(lines < 260, `${file} should stay under 260 lines (got ${lines})`);
    }
    const stateSrc = fs.readFileSync(path.join(LIB_DIR, 'language-state.js'), 'utf8');
    assert.doesNotMatch(stateSrc, /from\s+['"]\.\/dom\.js['"]/);
  });
});

describe('language-catalog pure helpers', () => {
  it('unifies pair lookup, alias matching, includeActive, fallback, and hyphen-split composition with consistent label', () => {
    const enFr = { id: 'en-fr', aliases: ['english-french'], base: EN, target: FR };
    const active = { id: 'en-ar', base: EN, target: AR };
    const catalog = {
      activePair: active,
      availablePairs: [enFr],
      availableProfiles: [EN, FR, AR],
    };

    assert.equal(lookupLanguagePair('en-ar', catalog), active);
    assert.equal(lookupLanguagePair('en-ar', { ...catalog, includeActive: false, fallback: null })?.label, 'English → Arabic');
    assert.equal(lookupLanguagePair('english-french', catalog)?.id, 'en-fr');

    const composed = lookupLanguagePair('fr-ar', { ...catalog, fallback: null });
    assert.equal(composed?.id, 'fr-ar');
    assert.equal(composed?.label, 'French → Arabic');
    assert.equal(composed?.base.code, 'fr');
    assert.equal(composed?.target.code, 'ar');

    assert.equal(lookupLanguagePair('xx-yy', { ...catalog, fallback: null }), null);
    assert.equal(lookupLanguagePair('', { ...catalog, fallback: active }), active);
  });

  it('builds Cartesian pairs, finds by id, clones deeply, and merges profiles safely', () => {
    const enFr = { id: 'en-fr', base: EN, target: FR, sample: 'bonjour' };
    const all = buildAllSupportedPairs({
      availablePairs: [enFr],
      availableProfiles: [EN, FR, AR],
      activePair: enFr,
    });
    assert.equal(all.length, 6);
    assert.equal(findSupportedPairById('ar-fr', { availablePairs: [enFr], availableProfiles: [EN, FR, AR] })?.label, 'Arabic → French');
    assert.equal(pairLabel({ base: EN, target: FR }), 'English → French');
    assert.equal(pairLabel(null), '');

    const cloned = clonePair(enFr);
    cloned.base.tts_locales.push('en-GB');
    assert.deepEqual(enFr.base.tts_locales, ['en-US']);

    const merged = mergeProfile(
      { code: 'fr', stopwords: ['le'], tts_locales: ['fr-FR'], stem_rules: { a: 1 } },
      { code: 'fr', name: 'French' },
    );
    assert.deepEqual(merged.stopwords, ['le']);
    assert.deepEqual(merged.tts_locales, ['fr-FR']);
    assert.deepEqual(merged.stem_rules, { a: 1 });
  });
});

describe('language-reading-aids pure helpers', () => {
  it('computes active and registered reading aids without global store state', () => {
    const enJa = { id: 'en-ja', base: EN, target: JA };
    const active = activeReadingAids(enJa);
    assert.equal(active.length, 1);
    assert.equal(active[0].id, 'furigana');
    assert.equal(active[0].lang, 'ja');

    const reg = registeredReadingAids({ pairs: [enJa], profiles: [JA] });
    assert.deepEqual(reg.map((a) => a.id), ['furigana']);
    assert.deepEqual(registeredReadingAidIds({ pairs: [enJa] }), ['furigana']);
    assert.equal(isRegisteredReadingAid('FURIGANA', { pairs: [enJa] }), true);
    assert.equal(isRegisteredReadingAid('pinyin', { pairs: [enJa] }), false);
    assert.equal(isRegisteredReadingAid('', { pairs: [enJa] }), false);
  });
});

describe('language-bidi pure helpers', () => {
  it('builds RTL/LTR attributes, wrapBdi, DOM setters, and deduplicated accentChars', () => {
    const enAr = { id: 'en-ar', base: EN, target: AR };
    const arEn = { id: 'ar-en', base: AR, target: EN };
    const arJa = { id: 'ar-ja', base: AR, target: JA };
    const enFr = { id: 'en-fr', base: EN, target: FR };

    assert.equal(targetDirAttr(enAr), ' dir="rtl"');
    assert.equal(targetDirAttr(enFr), '');
    assert.equal(proseDirection('target', enAr), 'rtl');
    assert.equal(proseDirection('bilingual', enAr), 'ltr');
    assert.equal(proseDirection('fade', enAr), 'ltr');
    assert.equal(proseDirection('target', arEn), 'ltr');
    assert.equal(proseDirection('bilingual', arEn), 'rtl');
    assert.equal(proseDirection('fade', arEn), 'rtl');
    assert.equal(proseDirection('target', arJa), 'ltr');
    assert.equal(proseDirection('bilingual', arJa), 'rtl');
    assert.equal(proseDirection('fade', arJa), 'rtl');
    assert.equal(targetLangAttr(enAr), 'lang="ar"');
    assert.equal(targetTextAttrs(enAr), 'lang="ar" dir="rtl"');
    assert.equal(baseTextAttrs(enAr), 'lang="en" dir="ltr"');
    assert.equal(contextTextAttrs(), 'dir="auto"');
    assert.equal(readingTextAttrs('marhaba', enAr), 'lang="ar-Latn" dir="ltr"');
    assert.equal(readingTextAttrs('مرحبا', enAr), 'lang="ar" dir="rtl"');
    assert.equal(wrapBdi('<ar>', { attrs: 'dir="rtl"' }), '<bdi dir="rtl">&lt;ar&gt;</bdi>');
    assert.equal(wrapBdi('<b>ok</b>', { escaped: true }), '<bdi><b>ok</b></bdi>');
    assert.deepEqual(accentChars(enFr), ['é', 'è', 'ç', 'œ']);

    const attrs = new Map();
    const el = {
      setAttribute(k, v) { attrs.set(k, v); },
      removeAttribute(k) { attrs.delete(k); },
    };
    setTargetLang(el, enAr);
    assert.equal(attrs.get('lang'), 'ar');
    assert.equal(attrs.get('dir'), 'rtl');
    setContextTextAttrs(el);
    assert.equal(attrs.get('dir'), 'auto');
    assert.equal(attrs.has('lang'), false);
  });
});

describe('unified hydration and lazy refresh in language-state', () => {
  it('hydrates full profiles lazily and refreshes existing slim pairs via the shared helper', async () => {
    const prev = getLanguagePair();
    try {
      resetFullProfileCache();
      const slimFr = { code: 'fr', name: 'French', direction: 'ltr', tts_locales: ['fr-FR'] };
      hydrateLanguage({
        active: 'en-fr',
        pairs: [{ id: 'en-fr', base: EN, target: slimFr }],
        profiles: [EN, slimFr],
      });
      assert.equal(hasFullLanguagePairMetadata('en-fr'), false);

      const fullEn = { ...EN, stopwords: ['the'], abbreviations: ['Mr'], accent_chars: '', stem_rules: {} };
      const fullFr = { ...FR, stopwords: ['le'], abbreviations: ['M'], accent_chars: 'éè', stem_rules: {} };
      const resolved = await ensureLanguagePairDetails('fr-en', async () => ({
        profiles: [fullEn, fullFr],
      }));
      assert.equal(resolved.id, 'fr-en');
      assert.equal(resolved.label, 'French → English');
      assert.equal(hasFullLanguagePairMetadata('en-fr'), true);
      assert.deepEqual(getAvailablePairs()[0].target.stopwords, ['le']);

      // resolveLanguagePair exposes includeActive option consistently
      const withoutActive = resolveLanguagePair('en-fr', { includeActive: false, fallback: null });
      assert.equal(withoutActive?.id, 'en-fr');

      // loadLanguagePair handles non-function fetcher and fetch errors safely
      assert.equal(await loadLanguagePair(null), getLanguagePair());
      assert.equal(await loadLanguagePair(async () => { throw new Error('offline'); }), getLanguagePair());
    } finally {
      setLanguagePair(prev);
    }
  });
});
