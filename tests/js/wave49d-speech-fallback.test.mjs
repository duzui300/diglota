import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import {
  inferBilingualRuns,
  speakBilingualText,
} from '../../packages/ui/static/js/lib/speech-bilingual.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');

const EN_ES = {
  id: 'en-es',
  base: {
    code: 'en',
    name: 'English',
    script: 'latin',
    word_spaced: true,
    tts_locales: ['en-US'],
    accent_chars: '',
    stopwords: ['the', 'a', 'an', 'of', 'to', 'in', 'and', 'for', 'with', 'on', 'at', 'by', 'from', 'is', 'are', 'was', 'were'],
  },
  target: {
    code: 'es',
    name: 'Spanish',
    script: 'latin',
    word_spaced: true,
    tts_locales: ['es-ES'],
    accent_chars: 'áéíóúüñ¡¿',
    stopwords: ['el', 'la', 'los', 'las', 'un', 'una', 'de', 'del', 'al', 'en', 'con', 'por', 'para', 'que', 'y', 'es', 'son'],
  },
};

const EN_FR = {
  id: 'en-fr',
  base: EN_ES.base,
  target: {
    code: 'fr',
    name: 'French',
    script: 'latin',
    word_spaced: true,
    tts_locales: ['fr-FR'],
    accent_chars: 'àâæçéèêëîïôœùûüÿ',
    stopwords: ['le', 'la', 'les', 'un', 'une', 'des', 'du', 'de', 'et', 'dans', 'avec', 'pour', 'que'],
    stem_rules: {
      strip_proclitics: ["l'", "d'", "j'", "qu'"],
      min_stem: 3,
    },
  },
};

const EN_DE = {
  id: 'en-de',
  base: EN_ES.base,
  target: {
    code: 'de',
    name: 'German',
    script: 'latin',
    word_spaced: true,
    tts_locales: ['de-DE'],
    accent_chars: 'äöüß',
    stopwords: ['der', 'die', 'das', 'ein', 'eine', 'und', 'mit', 'von', 'zu', 'im'],
    stem_rules: {
      pre_replacements: [['ß', 'ss']],
      min_stem: 3,
    },
  },
};

const EN_JA = {
  id: 'en-ja',
  base: EN_ES.base,
  target: {
    code: 'ja',
    name: 'Japanese',
    script: 'kana',
    word_spaced: false,
    tts_locales: ['ja-JP'],
  },
};

describe('Wave 49D: term-anchored same-script fallback in inferBilingualRuns', () => {
  it('splits mixed same-script sentences around single-word and multi-word terms', () => {
    assert.deepEqual(
      inferBilingualRuns('I saw hola today', { term: 'hola', pair: EN_ES }),
      [
        { role: 'base', text: 'I saw' },
        { role: 'target', text: 'hola' },
        { role: 'base', text: 'today' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('We visited el museo yesterday.', { term: 'el museo', pair: EN_ES }),
      [
        { role: 'base', text: 'We visited' },
        { role: 'target', text: 'el museo' },
        { role: 'base', text: 'yesterday.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('I said hola and he said hola.', { term: 'hola', pair: EN_ES }),
      [
        { role: 'base', text: 'I said' },
        { role: 'target', text: 'hola' },
        { role: 'base', text: 'and he said' },
        { role: 'target', text: 'hola.' },
      ],
    );
  });

  it('matches diacritic-folded, apostrophe-variant, and pre_replacement orthography forms', () => {
    assert.deepEqual(
      inferBilingualRuns('I ordered café before work.', { term: 'cafe', pair: EN_ES }),
      [
        { role: 'base', text: 'I ordered' },
        { role: 'target', text: 'café' },
        { role: 'base', text: 'before work.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('We walked down die Straße at dusk.', { term: 'die Strasse', pair: EN_DE }),
      [
        { role: 'base', text: 'We walked down' },
        { role: 'target', text: 'die Straße' },
        { role: 'base', text: 'at dusk.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('She drank l’eau after running.', { term: "l'eau", pair: EN_FR }),
      [
        { role: 'base', text: 'She drank' },
        { role: 'target', text: 'l’eau' },
        { role: 'base', text: 'after running.' },
      ],
    );
  });

  it('attaches opening and closing punctuation cleanly around matched terms', () => {
    assert.deepEqual(
      inferBilingualRuns('I saw hola, then left.', { term: 'hola', pair: EN_ES }),
      [
        { role: 'base', text: 'I saw' },
        { role: 'target', text: 'hola,' },
        { role: 'base', text: 'then left.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('She shouted "¡hola!" loudly.', { term: 'hola', pair: EN_ES }),
      [
        { role: 'base', text: 'She shouted' },
        { role: 'target', text: '"¡hola!"' },
        { role: 'base', text: 'loudly.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('¡Hola!', { term: 'hola', pair: EN_ES }),
      [{ role: 'target', text: '¡Hola!' }],
    );
  });

  it('falls back to lemma and inflected surface forms via orthography-aware stem/proclitic matching', () => {
    assert.deepEqual(
      inferBilingualRuns('He heard them hablando loudly.', { term: 'habló', lemma: 'hablar', pair: EN_ES }),
      [
        { role: 'base', text: 'He heard them' },
        { role: 'target', text: 'hablando' },
        { role: 'base', text: 'loudly.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('They want to hablar soon.', { term: 'hablamos', lemma: 'hablar', pair: EN_ES }),
      [
        { role: 'base', text: 'They want to' },
        { role: 'target', text: 'hablar' },
        { role: 'base', text: 'soon.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns("She noticed l'amitié right away.", { term: 'amitié', pair: EN_FR }),
      [
        { role: 'base', text: 'She noticed' },
        { role: 'target', text: "l'amitié" },
        { role: 'base', text: 'right away.' },
      ],
    );

    assert.deepEqual(
      inferBilingualRuns('We practiced estudiaba yesterday.', { term: 'unrelated', lemma: 'estudiar', pair: EN_ES }),
      [
        { role: 'base', text: 'We practiced' },
        { role: 'target', text: 'estudiaba' },
        { role: 'base', text: 'yesterday.' },
      ],
    );
  });

  it('merges monolingual target sentences into a single target run via target cues', () => {
    assert.deepEqual(
      inferBilingualRuns('Ayer fuimos al museo con amigos.', { term: 'museo', pair: EN_ES }),
      [{ role: 'target', text: 'Ayer fuimos al museo con amigos.' }],
    );

    assert.deepEqual(
      inferBilingualRuns('Mañana visitamos el parque también.', { term: 'parque', pair: EN_ES }),
      [{ role: 'target', text: 'Mañana visitamos el parque también.' }],
    );
  });

  it('respects word boundaries, falls back to a single target run when unmatched, and keeps cross-script splitting unchanged', () => {
    assert.deepEqual(
      inferBilingualRuns('The scholarship opened today.', { term: 'hola', pair: EN_ES }),
      [{ role: 'target', text: 'The scholarship opened today.' }],
    );

    assert.deepEqual(
      inferBilingualRuns('I saw hola today', { pair: EN_ES }),
      [{ role: 'target', text: 'I saw hola today' }],
    );

    assert.deepEqual(
      inferBilingualRuns('I visited 東京 yesterday', { term: '東京', pair: EN_JA }),
      [
        { role: 'base', text: 'I visited' },
        { role: 'target', text: '東京' },
        { role: 'base', text: 'yesterday' },
      ],
    );
  });
});

describe('Wave 49D: speakBilingualText lemma forwarding and review.js integration', () => {
  it('speaks base and target voices using lemma fallback when context_runs is absent', async () => {
    hydrateLanguage({ active: 'en-es', pairs: [EN_ES] });
    const prevWin = globalThis.window;
    const prevUtter = globalThis.SpeechSynthesisUtterance;
    const spoken = [];

    class FakeUtterance {
      constructor(text) {
        this.text = text;
        this.lang = '';
        this.rate = 1;
      }
    }
    globalThis.SpeechSynthesisUtterance = FakeUtterance;
    globalThis.window = {
      speechSynthesis: {
        getVoices: () => [],
        cancel: () => {},
        speak: (utter) => {
          spoken.push({ text: utter.text, lang: utter.lang });
          setTimeout(() => utter.onend?.(), 0);
        },
      },
    };

    try {
      await speakBilingualText('We heard him hablando loudly.', {
        runs: null,
        term: 'hablamos',
        lemma: 'hablar',
        pair: EN_ES,
        provider: 'browser',
      });
      assert.deepEqual(
        spoken.map((s) => ({ text: s.text, langPrefix: String(s.lang).toLowerCase().split(/[-_]/)[0] })),
        [
          { text: 'We heard him', langPrefix: 'en' },
          { text: 'hablando', langPrefix: 'es' },
          { text: 'loudly.', langPrefix: 'en' },
        ],
      );
    } finally {
      globalThis.window = prevWin;
      globalThis.SpeechSynthesisUtterance = prevUtter;
    }
  });

  it('forwards card.lemma alongside card.term from review.js #card-context-hear handler', () => {
    const reviewSrc = fs.readFileSync(
      path.join(ROOT, 'packages/ui/static/js/views/review.js'),
      'utf8',
    );
    assert.match(
      reviewSrc,
      /speakBilingualText\(\s*card\.context\s*,\s*\{\s*runs:\s*card\.context_runs\s*,\s*term:\s*card\.term\s*,\s*lemma:\s*card\.lemma\s*\}\s*\)/,
    );
  });
});
