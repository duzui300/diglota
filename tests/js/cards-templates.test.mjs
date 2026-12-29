import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  EDITABLE_AID_FIELDS,
  FALLBACK_CARD_FIELDS,
  aggregateStageCounts,
  buildCardsSummaryHtml,
  buildPaginationHtml,
  cardEditAidFields,
  cardEditRowHtml,
  cardRowHtml,
  deckAidChipsHtml,
  emptyCardsMessage,
  stageChipsHtml,
} from '../../packages/ui/static/js/views/cards/templates.js';

describe('views/cards/templates.js pure builders', () => {
  const sampleCard = {
    id: 42,
    term: 'ventana',
    lemma: 'ventana',
    gloss: 'window',
    pos: 'noun',
    context: 'Abre la ventana.',
    note: 'feminine',
    stage: 'learning',
    reps: 2,
    lapses: 1,
    due_at: '2026-12-28T00:00:00Z',
    article_slug: 'morning-walk',
    article_title: 'Morning Walk',
  };

  it('renders read-row markup by default and edit-row markup when explicit editingId matches', () => {
    const readHtml = cardRowHtml(sampleCard);
    assert.match(readHtml, /<div class="deck-row" data-word-id="42">/);
    assert.match(readHtml, /data-edit-card="42"/);
    assert.doesNotMatch(readHtml, /data-edit-form="42"/);

    const nonMatchingHtml = cardRowHtml(sampleCard, { editingId: 99 });
    assert.match(nonMatchingHtml, /data-edit-card="42"/);
    assert.doesNotMatch(nonMatchingHtml, /data-edit-form="42"/);

    const editNumHtml = cardRowHtml(sampleCard, { editingId: 42 });
    assert.match(editNumHtml, /<div class="deck-row is-editing" data-word-id="42">/);
    assert.match(editNumHtml, /data-edit-form="42"/);

    const editStrHtml = cardRowHtml(sampleCard, { editingId: '42' });
    assert.equal(editStrHtml, cardEditRowHtml(sampleCard));
  });

  it('builds deck summary HTML across total, query, stage, and pagination states', () => {
    assert.equal(
      buildCardsSummaryHtml({ total: 12, matched: 12, query: '', stage: 'all', limit: 100, offset: 0, rows: new Array(12) }),
      '<strong>12</strong> saved',
    );

    assert.equal(
      buildCardsSummaryHtml({ total: 12, matched: 3, query: '<vent>', stage: 'all', limit: 100, offset: 0, rows: new Array(3) }),
      '<strong>12</strong> saved, <strong>3</strong> matching “&lt;vent&gt;”',
    );

    assert.equal(
      buildCardsSummaryHtml({ total: 12, matched: 4, query: '', stage: 'learning', limit: 100, offset: 0, rows: new Array(4) }),
      '<strong>12</strong> saved, <strong>4</strong> learning',
    );

    assert.equal(
      buildCardsSummaryHtml({ total: 250, matched: 250, query: '', stage: 'all', limit: 100, offset: 100, rows: new Array(50) }),
      '<strong>250</strong> saved, showing 101–150 of 250',
    );

    assert.equal(
      buildCardsSummaryHtml({ total: 20, matched: 20, query: '', stage: 'all', limit: 10, offset: 20, rows: [] }),
      '<strong>20</strong> saved, showing 0–20 of 20',
    );
  });

  it('builds pagination HTML only when needed and toggles Previous/Next disabled states', () => {
    assert.equal(
      buildPaginationHtml({ matched: 10, limit: 100, offset: 0, query: '', rows: new Array(10) }),
      '',
    );

    const firstPage = buildPaginationHtml({ matched: 250, limit: 100, offset: 0, query: '', rows: new Array(100) });
    assert.match(firstPage, /<nav class="deck-pagination" aria-label="Saved words pagination">/);
    assert.match(firstPage, /Showing 1–100 of 250 words/);
    assert.match(firstPage, /id="cards-prev" disabled>/);
    assert.match(firstPage, /id="cards-next" >/);

    const lastPage = buildPaginationHtml({ matched: 120, limit: 100, offset: 100, query: 'ven', rows: new Array(20) });
    assert.match(lastPage, /Showing 101–120 of 120 matches/);
    assert.match(lastPage, /id="cards-prev" >/);
    assert.match(lastPage, /id="cards-next" disabled>/);

    const emptyOffsetPage = buildPaginationHtml({ matched: 10, limit: 10, offset: 10, query: '', rows: [] });
    assert.match(emptyOffsetPage, /10 words total/);
  });

  it('aggregates stage counts and builds stage chip markup from stages map or rows fallback', () => {
    const fromMap = aggregateStageCounts({ stages: { new: 2, learning: 5, mature: 1 } });
    assert.equal(fromMap.allCount, 8);
    assert.equal(fromMap.counts.new, 2);
    assert.equal(fromMap.counts.learning, 5);
    assert.equal(fromMap.counts.mature, 1);

    const fromRows = aggregateStageCounts({
      rows: [{ stage: 'new' }, { stage: 'new' }, { stage: 'young' }],
    });
    assert.equal(fromRows.allCount, 3);
    assert.equal(fromRows.counts.new, 2);
    assert.equal(fromRows.counts.young, 1);

    const chips = stageChipsHtml({
      stage: 'mature',
      stages: { new: 2, learning: 0, mature: 0 },
    });
    assert.match(chips, /data-stage="all" aria-pressed="false"/);
    assert.match(chips, /All <span class="muted">2<\/span>/);
    assert.match(chips, /data-stage="new" aria-pressed="false"/);
    assert.doesNotMatch(chips, /data-stage="learning"/);
    assert.match(chips, /class="choice sm active" data-stage="mature" aria-pressed="true"/);
  });

  it('returns context-aware empty deck messages', () => {
    assert.equal(emptyCardsMessage({ query: 'hola' }), 'No saved word matches that.');
    assert.equal(emptyCardsMessage({ stage: 'learning' }), 'No saved words in this stage.');
    assert.equal(emptyCardsMessage({ offset: 100 }), 'No saved words on this page.');
    assert.equal(
      emptyCardsMessage({ targetLanguageName: 'Spanish' }),
      'Nothing saved yet. Click any Spanish word while reading.',
    );
  });

  it('exports aid field constants and orders fallback + active reading aid fields predictably', () => {
    assert.deepEqual(EDITABLE_AID_FIELDS, ['reading', 'hanja', 'ipa', 'pronunciation_note']);
    assert.equal(FALLBACK_CARD_FIELDS.length, 3);

    const fields = cardEditAidFields(
      { reading: 'きょう', hanja: '今日', ipa: '/kjoː/', pronunciation_note: 'short vowel' },
      [],
    );
    assert.deepEqual(fields.map((f) => f.name), ['reading', 'hanja', 'ipa', 'pronunciation_note']);
    assert.equal(fields[3].value, 'short vowel');

    const chips = deckAidChipsHtml({ hanja: '經濟', ipa: '/kjʌŋdʑe/' });
    assert.match(chips, /aid-hanja/);
    assert.match(chips, /aid-ipa/);
  });
});
