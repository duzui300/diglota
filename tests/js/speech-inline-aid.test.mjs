import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

import { getLanguagePair } from '../../packages/ui/static/js/lib/language.js';
import {
  chunkTextForSpeech,
  registerSpeechTextPairGetter,
  sanitizeSpeechText,
} from '../../packages/ui/static/js/lib/speech-text.js';
import {
  registerWebSpeechPairGetter,
  utteranceFor,
} from '../../packages/ui/static/js/lib/speech-web-voices.js';

const EN_RU_PAIR = {
  id: 'en-ru',
  base: {
    code: 'en',
    name: 'English',
    script: 'latin',
    word_spaced: true,
    tts_locales: ['en-US', 'en'],
    tts_rate: 1.0,
    reading_aids: [],
  },
  target: {
    code: 'ru',
    name: 'Russian',
    script: 'cyrillic',
    word_spaced: true,
    tts_locales: ['ru-RU', 'ru'],
    tts_rate: 0.94,
    reading_aids: [
      {
        id: 'stress',
        label: 'Stress',
        kind: 'inline',
        default_mode: 'adaptive',
        applies_to: 'target',
        modes: ['adaptive', 'all', 'off'],
        strip_pattern: '\\u0301',
        card_field: 'reading',
        card_label: 'Stress',
      },
    ],
  },
};

const EN_HE_SYNTHETIC_PAIR = {
  id: 'en-he',
  base: EN_RU_PAIR.base,
  target: {
    code: 'he',
    name: 'Hebrew',
    script: 'hebrew',
    word_spaced: true,
    tts_locales: ['he-IL', 'he'],
    tts_rate: 1.0,
    reading_aids: [
      {
        id: 'niqqud',
        label: 'Niqqud',
        kind: 'inline',
        default_mode: 'adaptive',
        applies_to: 'target',
        modes: ['adaptive', 'all', 'off'],
        strip_pattern: '[\\u0591-\\u05c7]',
        card_field: 'reading',
        card_label: 'Transliteration',
      },
    ],
  },
};

class FakeUtterance {
  constructor(text) {
    this.text = text;
    this.lang = '';
    this.rate = 1.0;
    this.voice = null;
  }
}

describe('browser speech inline-aid sanitization', () => {
  const originalUtterance = globalThis.SpeechSynthesisUtterance;

  afterEach(() => {
    registerSpeechTextPairGetter(() => getLanguagePair());
    registerWebSpeechPairGetter(() => getLanguagePair());
    if (originalUtterance === undefined) {
      delete globalThis.SpeechSynthesisUtterance;
    } else {
      globalThis.SpeechSynthesisUtterance = originalUtterance;
    }
  });

  it('strips Russian U+0301 stress marks and preserves ё via sanitizeSpeechText', () => {
    assert.equal(
      sanitizeSpeechText('Молоко́ и пека́рня, ещё ребёнку.', { role: 'target', pair: EN_RU_PAIR }),
      'Молоко и пекарня, ещё ребёнку.',
    );
    // Fallback strips stray U+0301 even without reading_aids metadata
    assert.equal(sanitizeSpeechText('молоко́'), 'молоко');
    // NFC Latin accents remain untouched
    assert.equal(sanitizeSpeechText('café mañana', { role: 'base', pair: EN_RU_PAIR }), 'café mañana');
  });

  it('declaratively strips active inline-aid marks for any profile declaring strip_pattern', () => {
    assert.equal(
      sanitizeSpeechText('שָׁלוֹם', { role: 'target', pair: EN_HE_SYNTHETIC_PAIR }),
      'שלום',
    );
  });

  it('strips U+0301 in chunkTextForSpeech while keeping chunk offsets aligned with sanitized text', () => {
    const raw = 'У́тром мы зашли́ в пека́рню. Пото́м мы купи́ли све́жее молоко́ и тёплый хлеб.';
    const expectedClean = 'Утром мы зашли в пекарню. Потом мы купили свежее молоко и тёплый хлеб.';
    const chunks = chunkTextForSpeech(raw, { role: 'target', maxChars: 35, pair: EN_RU_PAIR });
    assert.ok(chunks.length >= 2);
    for (const chunk of chunks) {
      assert.equal(chunk.text.includes('\u0301'), false);
      assert.equal(expectedClean.slice(chunk.offset, chunk.offset + chunk.text.length), chunk.text);
    }
  });

  it('strips U+0301 and active inline aids in utteranceFor before creating SpeechSynthesisUtterance', () => {
    globalThis.SpeechSynthesisUtterance = FakeUtterance;
    registerSpeechTextPairGetter(() => EN_RU_PAIR);
    registerWebSpeechPairGetter(() => EN_RU_PAIR);

    const ruUtterance = utteranceFor('молоко́ и пека́рня', 'target', 1.0, { pair: EN_RU_PAIR });
    assert.equal(ruUtterance.text, 'молоко и пекарня');
    assert.equal(ruUtterance.text.includes('\u0301'), false);
    assert.equal(ruUtterance.lang, 'ru-RU');

    const heUtterance = utteranceFor('שָׁלוֹם', 'target', 1.0, { pair: EN_HE_SYNTHETIC_PAIR });
    assert.equal(heUtterance.text, 'שלום');
  });
});
