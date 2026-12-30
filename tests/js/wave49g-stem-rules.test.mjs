import assert from 'node:assert/strict';
import test from 'node:test';

import { setLanguagePair, stemWord } from '../../packages/ui/static/js/lib/language.js';

function makePair(code, stemRules, extra = {}) {
  return {
    id: `en-${code}`,
    base: { code: 'en', script: 'latin', min_stem_length: 3, stem_rules: {} },
    target: {
      code,
      script: 'latin',
      min_stem_length: 3,
      stem_rules: stemRules,
      ...extra,
    },
  };
}

test('German declarative ge- prefix, separable -ge- infix, and prefix_strip_suffixes', () => {
  const dePair = makePair('de', {
    normalize: 'fold',
    pre_replacements: [['ß', 'ss']],
    prefix_preserve_words: ['gesicht'],
    strip_infixes: [['auf', 'ge'], ['ein', 'ge']],
    min_infix_stem: 4,
    strip_prefixes: ['ge'],
    min_prefix_stem: 4,
    prefix_strip_suffixes: ['t'],
    irregulars: { verstanden: 'versteh' },
    suffixes: ['tet', 'ten', 'en', 'er', 'e'],
    min_stem: 3,
    min_word_len_for_suffix: 4,
    max_len: 0,
  });
  setLanguagePair(dePair);

  assert.equal(stemWord('gemacht'), 'mach');
  assert.equal(stemWord('gesagt'), 'sag');
  assert.equal(stemWord('gearbeitet'), 'arbei');
  assert.equal(stemWord('aufgemacht'), 'aufmach');
  assert.equal(stemWord('eingekauft'), 'einkauf');
  assert.equal(stemWord('verstanden'), 'versteh');
  assert.equal(stemWord('Licht'), 'licht');
  assert.equal(stemWord('Gesicht'), 'gesicht');
});

test('Arabic declarative bare_proclitics, imperfective strip_prefixes, duals, and irregulars', () => {
  const arPair = makePair(
    'ar',
    {
      normalize: 'fold',
      pre_replacements: [['أ', 'ا'], ['إ', 'ا'], ['آ', 'ا'], ['ى', 'ي'], ['ة', 'ه']],
      preserve_words: ['الله', 'انسان'],
      prefix_preserve_words: ['بدايه'],
      strip_proclitics: ['وال', 'بال', 'ال'],
      min_proclitic_stem: 2,
      bare_proclitics: ['وب', 'و', 'ب', 'ك'],
      min_bare_proclitic_stem: 4,
      strip_prefixes: ['ي', 'ت', 'ا', 'ن'],
      min_prefix_stem: 3,
      irregulars: { وفي: 'في', يكون: 'كان', انسان: 'انسان' },
      suffixes: ['تان', 'ون', 'ان', 'ه'],
      min_stem: 3,
      min_word_len_for_suffix: 4,
      max_len: 0,
    },
    { script: 'arabic', min_stem_length: 2 },
  );
  setLanguagePair(arPair);

  assert.equal(stemWord('وَفِي'), 'في');
  assert.equal(stemWord('بِهُدُوء'), 'هدوء');
  assert.equal(stemWord('وبهدوء'), 'هدوء');
  assert.equal(stemWord('يكتب'), 'كتب');
  assert.equal(stemWord('تكتب'), 'كتب');
  assert.equal(stemWord('أكتب'), 'كتب');
  assert.equal(stemWord('نكتب'), 'كتب');
  assert.equal(stemWord('كتابان'), 'كتاب');
  assert.equal(stemWord('مدرستان'), 'مدرس');
  assert.equal(stemWord('بداية'), 'بداي');
  assert.equal(stemWord('الإنسان'), 'انسان');
  assert.equal(stemWord('يكون'), 'كان');
});

test('bare_proclitics and strip_prefixes irregular re-lookup branches', () => {
  const synthPair = makePair('xx', {
    normalize: 'fold',
    bare_proclitics: ['w'],
    min_bare_proclitic_stem: 3,
    strip_prefixes: ['ge'],
    min_prefix_stem: 3,
    irregulars: { foo: 'bar', baz: 'qux' },
    suffixes: [],
    min_stem: 3,
    max_len: 0,
  });
  setLanguagePair(synthPair);

  assert.equal(stemWord('wfoo'), 'bar');
  assert.equal(stemWord('gebaz'), 'qux');
});
