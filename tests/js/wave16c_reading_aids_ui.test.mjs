import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { hydrateLanguage } from '../../packages/ui/static/js/lib/language.js';
import { cardEditAidFields, cardEditRowHtml, cardRowHtml } from '../../packages/ui/static/js/views/cards.js';
import {
  buildCardStageHtml,
  cardAidsAnswerHtml,
  normalizeReviewAidMode,
  reviewShellHtml,
} from '../../packages/ui/static/js/views/study-tabs.js';
import { evaluateProduceAnswer } from '../../packages/ui/static/js/views/review.js';

const PAIRS_PAYLOAD = {
  active: 'en-es',
  pairs: [
    {
      id: 'en-es',
      base: { code: 'en', name: 'English' },
      target: { code: 'es', name: 'Spanish' },
      reading_aids: [{
        id: 'ipa', label: 'IPA', kind: 'phonetic', default_mode: 'off', applies_to: 'target',
        role: 'target', lang: 'es', modes: ['off', 'on'],
        card_field: 'ipa', card_label: 'IPA', card_placeholder: '/.../',
      }],
    },
    {
      id: 'en-fr',
      base: { code: 'en', name: 'English' },
      target: { code: 'fr', name: 'French' },
      reading_aids: [{
        id: 'ipa', label: 'IPA', kind: 'phonetic', default_mode: 'off', applies_to: 'target',
        role: 'target', lang: 'fr', modes: ['off', 'on'],
        card_field: 'ipa', card_label: 'IPA', card_placeholder: '/.../',
      }],
    },
    {
      id: 'en-ja',
      base: { code: 'en', name: 'English' },
      target: { code: 'ja', name: 'Japanese' },
      reading_aids: [{
        id: 'furigana', label: 'Furigana', kind: 'ruby', default_mode: 'adaptive', applies_to: 'both',
        role: 'target', lang: 'ja', modes: ['adaptive', 'all', 'off'],
        card_field: 'reading', card_label: 'Reading (furigana)', card_placeholder: 'Reading (hiragana, pinyin…)',
        hydrate_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf\\u3005]', split_trailing_okurigana: true,
        aid_script_pattern: '[\\u3040-\\u309f\\u30a0-\\u30ff]',
      }],
    },
    {
      id: 'en-ko',
      base: { code: 'en', name: 'English' },
      target: { code: 'ko', name: 'Korean' },
      reading_aids: [{
        id: 'hanja', label: 'Hanja', kind: 'ruby', default_mode: 'off', applies_to: 'both',
        role: 'target', lang: 'ko', modes: ['adaptive', 'all', 'off'],
        card_field: 'hanja', card_label: 'Hanja', card_placeholder: 'Sino-Korean hanja (e.g. 經濟)',
        card_lang: 'zh-Hant', hydrate_script_pattern: '[\\uac00-\\ud7af]',
        aid_script_pattern: '[\\u4e00-\\u9fff\\u3400-\\u4dbf]', base_script_pattern: '[\\uac00-\\ud7af\\u1100-\\u11ff\\u3130-\\u318f]',
      }],
    },
  ],
};

describe('Wave 16C: Saved words and review reading aids UI', () => {
  beforeEach(() => {
    hydrateLanguage(PAIRS_PAYLOAD);
  });

  it('renders profile-driven aid inputs for Japanese, Korean, Spanish, and French', () => {
    hydrateLanguage({ ...PAIRS_PAYLOAD, active: 'en-ja' });
    const jaNames = cardEditAidFields({ id: 1, term: '商店街' }).map((f) => f.name);
    assert.deepEqual(jaNames, ['reading', 'pronunciation_note']);

    hydrateLanguage({ ...PAIRS_PAYLOAD, active: 'en-ko' });
    const koNames = cardEditAidFields({ id: 2, term: '경제' }).map((f) => f.name);
    assert.deepEqual(koNames, ['hanja', 'pronunciation_note']);

    hydrateLanguage({ ...PAIRS_PAYLOAD, active: 'en-es' });
    const esNames = cardEditAidFields({ id: 3, term: 'hablar' }).map((f) => f.name);
    assert.deepEqual(esNames, ['ipa', 'pronunciation_note']);

    hydrateLanguage({ ...PAIRS_PAYLOAD, active: 'en-fr' });
    const frNames = cardEditAidFields({ id: 4, term: 'beaucoup' }).map((f) => f.name);
    assert.deepEqual(frNames, ['ipa', 'pronunciation_note']);
  });

  it('always includes pre-populated reading aid fields regardless of active language pair', () => {
    hydrateLanguage({ ...PAIRS_PAYLOAD, active: 'en-es' });
    const card = {
      id: 9,
      term: '商店街',
      reading: 'しょうてんがい',
      hanja: '商店街',
      ipa: '/ɕoːteŋɡai/',
      pronunciation_note: 'long initial o',
    };
    const names = cardEditAidFields(card).map((f) => f.name);
    assert.deepEqual(names, ['reading', 'hanja', 'ipa', 'pronunciation_note']);

    const html = cardEditRowHtml(card);
    assert.match(html, /name="reading"/);
    assert.match(html, /name="hanja"/);
    assert.match(html, /name="ipa"/);
    assert.match(html, /name="pronunciation_note"/);
    assert.match(html, /long initial o/);
  });

  it('displays pronunciation_note on Saved Words deck rows', () => {
    const html = cardRowHtml({
      id: 42,
      term: 'beaucoup',
      lemma: 'beaucoup',
      gloss: 'a lot',
      ipa: '/boku/',
      pronunciation_note: 'silent final p',
      stage: 'new',
      reps: 0,
      lapses: 0,
    });
    assert.match(html, /class="card-pron-note"/);
    assert.match(html, /silent final p/);
    assert.match(html, /\/boku\//);
  });

  it('renders 3-state Off / Hint / Show control in reviewShellHtml and normalizes invalid modes', () => {
    assert.equal(normalizeReviewAidMode('off'), 'off');
    assert.equal(normalizeReviewAidMode('hint'), 'hint');
    assert.equal(normalizeReviewAidMode('show'), 'show');
    assert.equal(normalizeReviewAidMode('invalid'), 'hint');

    const html = reviewShellHtml({
      dueCount: 3,
      savedCount: 10,
      langLabel: 'Japanese',
      reviewMode: 'recognise',
      reviewAutoAudio: false,
      reviewAidMode: 'show',
      queueLength: 3,
    });
    assert.match(html, /id="review-aid-mode"/);
    assert.match(html, /data-aid-mode="off"[^>]*aria-pressed="false"/);
    assert.match(html, /data-aid-mode="hint"[^>]*aria-pressed="false"/);
    assert.match(html, /data-aid-mode="show"[^>]*class="active"[^>]*aria-pressed="true"/);
  });

  it('applies Off, Hint, and Show modes on Recognise card front while keeping answer face complete', () => {
    const card = {
      term: '商店街',
      gloss: 'shopping street',
      reading: 'しょうてんがい',
      ipa: '/ɕoːteŋɡai/',
      pronunciation_note: 'long initial o',
      stage: 'new',
    };

    const offHtml = buildCardStageHtml(card, {
      isProduce: false, blank: null, langLabel: 'Japanese', index: 0, total: 1, reviewAidMode: 'off',
    });
    assert.doesNotMatch(offHtml, /しょうてんがい/);
    assert.doesNotMatch(offHtml, /\/ɕoːteŋɡai\//);
    assert.doesNotMatch(offHtml, /card-aid-hint-btn/);

    const hintHtml = buildCardStageHtml(card, {
      isProduce: false, blank: null, langLabel: 'Japanese', index: 0, total: 1, reviewAidMode: 'hint',
    });
    assert.match(hintHtml, /id="card-aid-hint-btn"/);
    assert.match(hintHtml, /id="card-aid-hint" hidden>.*しょうてんがい.*\/ɕoːteŋɡai\//);

    const showHtml = buildCardStageHtml(card, {
      isProduce: false, blank: null, langLabel: 'Japanese', index: 0, total: 1, reviewAidMode: 'show',
    });
    assert.doesNotMatch(showHtml, /id="card-aid-hint-btn"/);
    assert.match(showHtml, /class="card-aids".*しょうてんがい.*\/ɕoːteŋɡai\//);

    // Revealed answer face always includes all aids + pronunciation_note.
    const answerHtml = cardAidsAnswerHtml(card);
    assert.match(answerHtml, /しょうてんがい/);
    assert.match(answerHtml, /\/ɕoːteŋɡai\//);
    assert.match(answerHtml, /long initial o/);
  });

  it('accepts valid reading answers in Produce mode without marking them as diff', () => {
    const card = { term: '商店街', lemma: '商店街', reading: 'しょうてんがい' };
    assert.deepEqual(evaluateProduceAnswer('しょうてんがい', card), { kind: 'reading' });
    assert.deepEqual(evaluateProduceAnswer('商店街', card), { kind: 'exact' });
    assert.deepEqual(evaluateProduceAnswer('ぜんぜんちがう', card), { kind: 'diff' });
  });
});
