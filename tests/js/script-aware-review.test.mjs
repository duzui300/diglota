import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { getLanguagePair, setLanguagePair } from '../../packages/ui/static/js/lib/language-state.js';
import {
  applyReplacements,
  foldOrthography,
  foldOrthographyWithMap,
  getPreReplacements,
  normalizeApostrophes,
} from '../../packages/ui/static/js/lib/language-orthography.js';
import { stemWord } from '../../packages/ui/static/js/lib/language-stemmer.js';
import { blankOut, highlightIn } from '../../packages/ui/static/js/lib/study-text.js';
import { evaluateProduceAnswer } from '../../packages/ui/static/js/views/review/produce-grading.js';
import { buildCardStageHtml } from '../../packages/ui/static/js/views/study-tabs.js';
import { refreshDuePill, store } from '../../packages/ui/static/js/lib/state.js';
import { viewReview } from '../../packages/ui/static/js/views/review.js';

const EN_BASE = {
  code: 'en',
  name: 'English',
  native_name: 'English',
  script: 'latin',
  direction: 'ltr',
  word_spaced: true,
  cased: true,
  stopwords: [],
  abbreviations: [],
  accent_chars: '',
  stem_rules: {},
};

const AR_PAIR = {
  id: 'en-ar',
  label: 'English → Arabic',
  base: EN_BASE,
  target: {
    code: 'ar',
    name: 'Arabic',
    native_name: 'العربية',
    script: 'arabic',
    direction: 'rtl',
    word_spaced: true,
    cased: false,
    min_word_length: 2,
    min_stem_length: 3,
    stopwords: ['في', 'من', 'على', 'و'],
    abbreviations: [],
    accent_chars: '',
    stem_rules: {
      normalize: 'fold',
      pre_replacements: [['أ', 'ا'], ['إ', 'ا'], ['آ', 'ا'], ['ٱ', 'ا'], ['ى', 'ي'], ['ة', 'ه']],
      preserve_words: ['الله', 'الذي', 'التي', 'الذين', 'اللواتي', 'اللاتي', 'الان', 'الي', 'الف', 'الم'],
      strip_proclitics: [
        'وبال', 'فبال', 'وكال', 'ولل', 'فلل',
        'وال', 'بال', 'كال', 'فال', 'لل', 'ال',
        'و', 'ب', 'ف', 'ي',
      ],
      min_stem: 3,
    },
  },
};

const RU_PAIR = {
  id: 'en-ru',
  label: 'English → Russian',
  base: EN_BASE,
  target: {
    code: 'ru',
    name: 'Russian',
    native_name: 'Русский',
    script: 'cyrillic',
    direction: 'ltr',
    word_spaced: true,
    cased: true,
    min_word_length: 3,
    min_stem_length: 3,
    stopwords: ['и', 'в', 'на'],
    abbreviations: [],
    accent_chars: 'ёЁ',
    stem_rules: {
      normalize: 'nfc',
      pre_replacements: [['ё', 'е']],
      min_stem: 3,
    },
  },
};

const ES_PAIR = {
  id: 'en-es',
  label: 'English → Spanish',
  base: EN_BASE,
  target: {
    code: 'es',
    name: 'Spanish',
    native_name: 'Español',
    script: 'latin',
    direction: 'ltr',
    word_spaced: true,
    cased: true,
    accent_chars: 'áéíóúüñ',
    stopwords: ['el', 'la', 'de'],
    abbreviations: [],
    stem_rules: {},
  },
};

const FR_PAIR = {
  id: 'en-fr',
  label: 'English → French',
  base: EN_BASE,
  target: {
    code: 'fr',
    name: 'French',
    native_name: 'Français',
    script: 'latin',
    direction: 'ltr',
    word_spaced: true,
    cased: true,
    accent_chars: 'éèêëàâçîïôùûüœ',
    stopwords: ['le', 'la', 'de'],
    abbreviations: [],
    stem_rules: {
      strip_proclitics: ["l'", "d'", "qu'"],
      min_stem: 3,
    },
  },
};

const DE_PAIR = {
  id: 'en-de',
  label: 'English → German',
  base: EN_BASE,
  target: {
    code: 'de',
    name: 'German',
    native_name: 'Deutsch',
    script: 'latin',
    direction: 'ltr',
    word_spaced: true,
    cased: true,
    accent_chars: 'äöüß',
    stopwords: ['der', 'die', 'das'],
    abbreviations: [],
    stem_rules: {
      pre_replacements: [['ß', 'ss']],
      min_stem: 3,
    },
  },
};

const JA_PAIR = {
  id: 'en-ja',
  label: 'English → Japanese',
  base: EN_BASE,
  target: {
    code: 'ja',
    name: 'Japanese',
    native_name: '日本語',
    script: 'kana',
    direction: 'ltr',
    word_spaced: false,
    cased: false,
    stopwords: ['こと', 'が', 'の', 'は', 'を', 'に', 'で'],
    abbreviations: [],
    accent_chars: '',
    stem_rules: {},
  },
};

const KO_PAIR = {
  id: 'en-ko',
  label: 'English → Korean',
  base: EN_BASE,
  target: {
    code: 'ko',
    name: 'Korean',
    native_name: '한국어',
    script: 'hangul',
    direction: 'ltr',
    word_spaced: true,
    cased: false,
    stopwords: ['수', '것', '및'],
    abbreviations: [],
    accent_chars: '',
    stem_rules: {},
  },
};

describe('script-aware cloze and highlight folding', () => {
  it('blanks and highlights vocalized/unvocalized Arabic while preserving original diacritics', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(AR_PAIR);

      // Vocalized term in unvocalized context
      assert.deepEqual(blankOut('قرأت كتاب جديد اليوم.', 'كِتَاب'), {
        sentence: 'قرأت _____ جديد اليوم.',
        kind: 'word',
        surface: 'كتاب',
      });
      assert.equal(
        highlightIn('قرأت كتاب جديد اليوم.', 'كِتَاب'),
        'قرأت <bdi><b>كتاب</b></bdi> جديد اليوم.',
      );

      // Unvocalized term in vocalized context (including trailing tanwin)
      assert.deepEqual(blankOut('قرأت كِتَابٌ جديدٌ اليوم.', 'كتاب'), {
        sentence: 'قرأت _____ جديدٌ اليوم.',
        kind: 'word',
        surface: 'كِتَابٌ',
      });
      assert.equal(
        highlightIn('قرأت كِتَابٌ جديدٌ اليوم.', 'كتاب'),
        'قرأت <bdi><b>كِتَابٌ</b></bdi> جديدٌ اليوم.',
      );

      // Pre-replacements: alef hamza and ta marbuta
      assert.deepEqual(blankOut('أحمد يقرأ في مَدْرَسَةٍ.', 'احمد'), {
        sentence: '_____ يقرأ في مَدْرَسَةٍ.',
        kind: 'word',
        surface: 'أحمد',
      });
      assert.equal(
        highlightIn('أحمد يقرأ في مَدْرَسَةٍ.', 'مدرسه'),
        'أحمد يقرأ في <bdi><b>مَدْرَسَةٍ</b></bdi>.',
      );
    } finally {
      setLanguagePair(prev);
    }
  });

  it('matches Arabic proclitics in blankOut and highlightIn while respecting preserve_words', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(AR_PAIR);

      // Definite article proclitic ال
      assert.deepEqual(blankOut('قرأت الكتاب في المكتبة.', 'كتاب'), {
        sentence: 'قرأت _____ في المكتبة.',
        kind: 'word',
        surface: 'الكتاب',
      });
      assert.equal(
        highlightIn('قرأت الكتاب في المكتبة.', 'كِتَاب'),
        'قرأت <bdi><b>الكتاب</b></bdi> في المكتبة.',
      );

      // Compound proclitic وبال
      assert.deepEqual(blankOut('تعلمت وبالكتاب فهمت الدرس.', 'كِتَاب'), {
        sentence: 'تعلمت _____ فهمت الدرس.',
        kind: 'word',
        surface: 'وبالكتاب',
      });
      assert.equal(
        highlightIn('تعلمت وبالكتاب فهمت الدرس.', 'كتاب'),
        'تعلمت <bdi><b>وبالكتاب</b></bdi> فهمت الدرس.',
      );

      // Vocalized proclitic token preserves all diacritics and prefixes
      assert.deepEqual(blankOut('قرأت بِالْكِتَابِ الجديد.', 'كِتَاب'), {
        sentence: 'قرأت _____ الجديد.',
        kind: 'word',
        surface: 'بِالْكِتَابِ',
      });
      assert.equal(
        highlightIn('قرأت بِالْكِتَابِ الجديد.', 'كتاب'),
        'قرأت <bdi><b>بِالْكِتَابِ</b></bdi> الجديد.',
      );

      // preserve_words guard: الله and الذي must NOT lose their ال prefix
      assert.equal(blankOut('الحمد لله والله أكبر.', 'له'), null);
      assert.equal(blankOut('هذا هو الرجل الذي جاء.', 'ذي'), null);
      assert.equal(highlightIn('هذا هو الرجل الذي جاء.', 'ذي'), 'هذا هو الرجل الذي جاء.');
      assert.deepEqual(blankOut('الحمد الله رب العالمين.', 'الله'), {
        sentence: 'الحمد _____ رب العالمين.',
        kind: 'word',
        surface: 'الله',
      });
    } finally {
      setLanguagePair(prev);
    }
  });

  it('folds Russian ё/е in blankOut and highlightIn while preserving original surface spelling', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(RU_PAIR);

      assert.deepEqual(blankOut('Он еще читает книгу.', 'ещё'), {
        sentence: 'Он _____ читает книгу.',
        kind: 'word',
        surface: 'еще',
      });
      assert.equal(
        highlightIn('Он еще читает книгу.', 'ещё'),
        'Он <b>еще</b> читает книгу.',
      );

      assert.deepEqual(blankOut('Он ещё читает книгу.', 'еще'), {
        sentence: 'Он _____ читает книгу.',
        kind: 'word',
        surface: 'ещё',
      });
      assert.equal(
        highlightIn('Он ещё читает книгу.', 'еще'),
        'Он <b>ещё</b> читает книгу.',
      );
    } finally {
      setLanguagePair(prev);
    }
  });

  it('maps German ß -> ss pre_replacements back to original offsets and leaves CJK/Kana unchanged', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(DE_PAIR);
      assert.deepEqual(blankOut('Die Straße ist lang.', 'Strasse'), {
        sentence: 'Die _____ ist lang.',
        kind: 'word',
        surface: 'Straße',
      });
      assert.equal(
        highlightIn('Die Straße ist lang.', 'Strasse'),
        'Die <b>Straße</b> ist lang.',
      );

      setLanguagePair(JA_PAIR);
      assert.deepEqual(blankOut('私は毎日学校へ行きます。', '学校'), {
        sentence: '私は毎日_____へ行きます。',
        kind: 'word',
        surface: '学校',
      });
      assert.equal(highlightIn('私は毎日学校へ行きます。', '学校'), '私は毎日<b>学校</b>へ行きます。');
    } finally {
      setLanguagePair(prev);
    }
  });

  it('normalizes apostrophe variants, combining marks, and pre_replacements via shared language-orthography helper', () => {
    assert.equal(normalizeApostrophes('l\u2018eau l\u2019eau l\u02BCeau'), "l'eau l'eau l'eau");
    assert.deepEqual(getPreReplacements(DE_PAIR), [['ß', 'ss']]);
    assert.equal(foldOrthography('Straße', DE_PAIR), 'strasse');
    assert.equal(foldOrthography('مَدْرَسَة', AR_PAIR), 'مدرسه');
    assert.equal(foldOrthography('عَلَى', AR_PAIR), 'علي');
    assert.equal(applyReplacements('straße', [['ß', 'ss']]), 'strasse');

    const mapped = foldOrthographyWithMap('Aujourd’hui Straße', DE_PAIR);
    assert.equal(mapped.folded, "aujourd'hui strasse");
    assert.equal(mapped.starts.length, mapped.folded.length);
    assert.equal(mapped.ends.length, mapped.folded.length);

    assert.equal(stemWord("l'eau", FR_PAIR), stemWord('l\u2019eau', FR_PAIR));
    assert.equal(stemWord("l'eau", FR_PAIR), stemWord('l\u2018eau', FR_PAIR));
    assert.equal(stemWord("l'eau", FR_PAIR), stemWord('l\u02BCeau', FR_PAIR));
    assert.equal(stemWord('Straße', DE_PAIR), stemWord('Strasse', DE_PAIR));
  });

  it('blanks and highlights French apostrophized words and elided contractions in full', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(FR_PAIR);

      assert.deepEqual(blankOut('Aujourd’hui il fait beau.', "aujourd'hui"), {
        sentence: '_____ il fait beau.',
        kind: 'word',
        surface: 'Aujourd’hui',
      });
      assert.deepEqual(blankOut('Aujourd\u02BChui il fait beau.', "aujourd'hui"), {
        sentence: '_____ il fait beau.',
        kind: 'word',
        surface: 'Aujourd\u02BChui',
      });
      assert.deepEqual(blankOut('J’aime l’eau fraîche.', "l'eau"), {
        sentence: 'J’aime _____ fraîche.',
        kind: 'word',
        surface: 'l’eau',
      });
      assert.deepEqual(blankOut('J’aime l’eau fraîche.', 'eau'), {
        sentence: 'J’aime _____ fraîche.',
        kind: 'word',
        surface: 'l’eau',
      });

      assert.equal(
        highlightIn('Aujourd’hui il fait beau.', "aujourd'hui"),
        '<b>Aujourd’hui</b> il fait beau.',
      );
      assert.equal(
        highlightIn('J’aime l’eau fraîche.', "l'eau"),
        'J’aime <b>l’eau</b> fraîche.',
      );
    } finally {
      setLanguagePair(prev);
    }
  });

  it('guards non-spaced and Hangul fallback blanking against isolated single characters and stopwords', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(KO_PAIR);
      assert.equal(blankOut('한국어를 잘 할 수 있어요.', '할 수 있다'), null);
      assert.deepEqual(blankOut('한국어를 잘 할 수 있다.', '할 수 있다'), {
        sentence: '한국어를 잘 _____.',
        kind: 'phrase',
        surface: '할 수 있다',
      });

      setLanguagePair(JA_PAIR);
      assert.equal(blankOut('それは本のことです。', 'ことができる'), null);
      assert.deepEqual(blankOut('彼は日本語を話すことができる。', 'ことができる'), {
        sentence: '彼は日本語を話す_____。',
        kind: 'word',
        surface: 'ことができる',
      });

      // Even with an empty stopword list, contiguous kana phrase fragments are not blanked.
      setLanguagePair({ ...JA_PAIR, target: { ...JA_PAIR.target, stopwords: [] } });
      assert.equal(blankOut('それは本のことです。', 'ことができる'), null);
    } finally {
      setLanguagePair(prev);
    }
  });

  it('highlights full spaced-script phrases, prioritizes exact before prefix, and enforces prefix min length 4', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(ES_PAIR);

      // Bilingual sentences with multi-word phrases must highlight the full phrase, not unrelated prefixes
      assert.equal(
        highlightIn('Always I go a veces al parque.', 'a veces'),
        'Always I go <b>a veces</b> al parque.',
      );
      assert.equal(
        highlightIn('He decided de repente to leave.', 'de repente'),
        'He decided <b>de repente</b> to leave.',
      );
      assert.equal(
        highlightIn('En realidad, the plan worked.', 'en realidad'),
        '<b>En realidad</b>, the plan worked.',
      );
      assert.equal(
        highlightIn('Sin embargo, she stayed calm.', 'sin embargo'),
        '<b>Sin embargo</b>, she stayed calm.',
      );
      assert.equal(
        highlightIn('Under the table sits un gato negro.', 'un gato'),
        'Under the table sits <b>un gato</b> negro.',
      );

      // Short words (< 4 chars) must not prefix-match unrelated words
      assert.equal(
        highlightIn('Iron is heavy, voy a ir mañana.', 'ir'),
        'Iron is heavy, voy a <b>ir</b> mañana.',
      );
      assert.equal(
        highlightIn('Iron is heavy, fui ayer.', 'ir'),
        'Iron is heavy, fui ayer.',
      );

      // Exact token match takes priority over earlier prefix match
      assert.equal(
        highlightIn('Los hablantes quieren hablar hoy.', 'hablar'),
        'Los hablantes quieren <b>hablar</b> hoy.',
      );

      // Recognise card falls back to card.lemma when short card.term does not match
      const html = buildCardStageHtml(
        {
          id: 2,
          term: 'ir',
          lemma: 'fui',
          gloss: 'to go',
          context: 'Iron is heavy, fui ayer.',
          stage: 'learning',
        },
        { isProduce: false, blank: null, langLabel: 'Spanish', index: 0, total: 1 },
      );
      assert.ok(html.includes('Iron is heavy, <b>fui</b> ayer.'), `expected lemma fallback highlight in: ${html}`);
      assert.ok(!html.includes('<b>Iron</b>'), `must not highlight unrelated prefix in: ${html}`);
    } finally {
      setLanguagePair(prev);
    }
  });
});

describe('lemma fallback in Recognise and Produce review views', () => {
  it('falls back to card.lemma in Recognise context highlighting when term does not match', () => {
    const prev = getLanguagePair();
    try {
      setLanguagePair(RU_PAIR);
      const html = buildCardStageHtml(
        {
          id: 1,
          term: 'шёл',
          lemma: 'идти',
          gloss: 'walked / to go',
          context: 'Мне нужно идти домой.',
          stage: 'learning',
        },
        { isProduce: false, blank: null, langLabel: 'Russian', index: 0, total: 1 },
      );
      assert.ok(html.includes('Мне нужно <b>идти</b> домой.'), `expected lemma highlight in: ${html}`);
    } finally {
      setLanguagePair(prev);
    }
  });

  it('falls back to card.lemma in Produce mode without an LLM and keeps context and sentence audio available', async () => {
    const prevPair = getLanguagePair();
    const prevMode = store.get('reviewMode', 'recognise');
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const makeEl = (tag = 'DIV') => {
      const attrs = new Map();
      const listeners = new Map();
      return {
        tagName: tag,
        id: '',
        className: '',
        hidden: false,
        disabled: false,
        value: '',
        innerHTML: '',
        textContent: '',
        dataset: {},
        style: {},
        classList: {
          toggle() {},
          add() {},
          remove() {},
          contains() { return false; },
        },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) ?? null; },
        removeAttribute(k) { attrs.delete(k); },
        addEventListener(type, fn) { listeners.set(type, fn); },
        removeEventListener(type) { listeners.delete(type); },
        focus() {},
        blur() {},
        setSelectionRange() {},
        closest() { return null; },
        querySelector() { return null; },
        querySelectorAll() { return []; },
      };
    };

    const viewEl = makeEl('MAIN');
    const readerBar = makeEl('DIV');
    const stageEl = makeEl('DIV');
    const clozeInput = makeEl('INPUT');
    const clozeCheck = makeEl('BUTTON');
    const cardHear = makeEl('BUTTON');
    const contextHear = makeEl('BUTTON');
    const undoBtn = makeEl('BUTTON');
    const autoAudio = makeEl('INPUT');
    const countEl = makeEl('SPAN');
    const cardAnswer = makeEl('DIV');
    const cardGrades = makeEl('DIV');
    const producePrompt = makeEl('DIV');

    const produceModeBtn = makeEl('BUTTON');
    produceModeBtn.dataset = { mode: 'produce' };
    const modeListeners = [];
    produceModeBtn.addEventListener = (type, fn) => {
      if (type === 'click') modeListeners.push(fn);
    };

    const bySelector = {
      '#view': viewEl,
      '#reader-bar': readerBar,
      '#review-stage': stageEl,
      '#cloze-answer': clozeInput,
      '#cloze-check': clozeCheck,
      '#card-hear': cardHear,
      '#card-face': makeEl('DIV'),
      '#card-context-hear': contextHear,
      '#review-undo': undoBtn,
      '#review-auto-audio': autoAudio,
      '#review-count': countEl,
      '#card-answer': cardAnswer,
      '#card-grades': cardGrades,
      '#produce-prompt': producePrompt,
    };
    viewEl.querySelectorAll = (sel) => (sel === '[data-mode]' ? [produceModeBtn] : []);

    const apiCalls = [];
    globalThis.document = {
      querySelector: (sel) => bySelector[sel] || null,
      querySelectorAll: (sel) => (sel === '[data-mode]' ? [produceModeBtn] : []),
      addEventListener() {},
      removeEventListener() {},
      getElementById: () => null,
    };
    globalThis.fetch = async (url) => {
      apiCalls.push(String(url));
      if (String(url).includes('/api/status')) {
        const body = { llm: { ready: false }, words: 1 };
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify(body),
          json: async () => body,
        };
      }
      if (String(url).includes('/api/review')) {
        const body = {
          due: 1,
          new_ready: 0,
          total_words: 1,
          cards: [{
            card_id: 'ru-1',
            term: 'шёл',
            lemma: 'идти',
            gloss: 'went / to go',
            pos: 'verb',
            context: 'Мне нужно идти домой.',
            stage: 'learning',
          }],
        };
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify(body),
          json: async () => body,
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    };

    try {
      setLanguagePair(RU_PAIR);
      await refreshDuePill();
      await viewReview();
      for (const fn of modeListeners) fn();

      assert.ok(
        stageEl.innerHTML.includes('class="cloze-sentence"'),
        'expected Produce mode to render cloze sentence via lemma fallback',
      );
      assert.ok(
        stageEl.innerHTML.includes('Мне нужно <span class="blank">_____</span> домой.'),
        'expected Produce cloze to blank lemma идти in context sentence',
      );
      assert.ok(
        stageEl.innerHTML.includes('id="card-context-hear"'),
        'expected sentence audio button to remain present in Produce card HTML',
      );
      assert.ok(
        !apiCalls.some((u) => u.includes('/api/review/cloze')),
        'expected no LLM /api/review/cloze request when lemma fallback matched locally',
      );
    } finally {
      setLanguagePair(prevPair);
      store.set('reviewMode', prevMode);
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('produce answer grading for Arabic, Russian, and Latin scripts', () => {
  it('grades unvocalized Arabic answers as exact against vocalized targets', () => {
    const arCard = { term: 'كِتَاب', lemma: 'كِتَابٌ' };
    assert.deepEqual(evaluateProduceAnswer('كتاب', arCard, AR_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('كِتَاب', arCard, AR_PAIR), { kind: 'exact' });
    assert.deepEqual(
      evaluateProduceAnswer('الكتاب', arCard, AR_PAIR, { expectedSurface: 'الْكِتَابِ' }),
      { kind: 'exact' },
    );
    assert.deepEqual(evaluateProduceAnswer('مكتبة', arCard, AR_PAIR), { kind: 'diff' });
  });

  it('grades Russian е variants as exact against ё targets while keeping й distinct from и', () => {
    const ruCard = { term: 'ещё', lemma: 'ещё' };
    assert.deepEqual(evaluateProduceAnswer('еще', ruCard, RU_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('ещё', ruCard, RU_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('ЕЩЕ', ruCard, RU_PAIR), { kind: 'exact' });

    const ruIrreg = { term: 'шёл', lemma: 'идти' };
    assert.deepEqual(evaluateProduceAnswer('шел', ruIrreg, RU_PAIR, { expectedSurface: 'идти' }), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('идти', ruIrreg, RU_PAIR, { expectedSurface: 'идти' }), { kind: 'exact' });

    const ruShortI = { term: 'мой' };
    assert.notEqual(evaluateProduceAnswer('мои', ruShortI, RU_PAIR).kind, 'exact');
  });

  it('keeps missing mandatory Latin accents as close for Spanish, French, and German', () => {
    assert.deepEqual(evaluateProduceAnswer('espanol', { term: 'español' }, ES_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('español', { term: 'español' }, ES_PAIR), { kind: 'exact' });

    assert.deepEqual(evaluateProduceAnswer('cafe', { term: 'café' }, FR_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('café', { term: 'café' }, FR_PAIR), { kind: 'exact' });

    assert.deepEqual(evaluateProduceAnswer('uber', { term: 'über' }, DE_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('über', { term: 'über' }, DE_PAIR), { kind: 'exact' });
  });

  it('grades German ß/ss and Arabic ة/ه and ى/ي variants as close while preserving exact strictness', () => {
    assert.deepEqual(evaluateProduceAnswer('Strasse', { term: 'Straße' }, DE_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('Straße', { term: 'Straße' }, DE_PAIR), { kind: 'exact' });

    assert.deepEqual(evaluateProduceAnswer('مدرسه', { term: 'مَدْرَسَة' }, AR_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('مدرسة', { term: 'مَدْرَسَة' }, AR_PAIR), { kind: 'exact' });

    assert.deepEqual(evaluateProduceAnswer('علي', { term: 'عَلَى' }, AR_PAIR), { kind: 'close' });
    assert.deepEqual(evaluateProduceAnswer('على', { term: 'عَلَى' }, AR_PAIR), { kind: 'exact' });

    assert.deepEqual(evaluateProduceAnswer("aujourd'hui", { term: 'aujourd’hui' }, FR_PAIR), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('l\u02BCeau', { term: "l'eau" }, FR_PAIR), { kind: 'exact' });
  });
});
