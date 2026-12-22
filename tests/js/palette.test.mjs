import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { scoreMatch } from '../../packages/ui/static/js/components/palette.js';

describe('palette.js scoreMatch', () => {
  it('returns 1 for empty or whitespace-only queries', () => {
    assert.equal(scoreMatch('', 'open settings', 'open settings config'), 1);
    assert.equal(scoreMatch('   ', 'open settings', 'open settings config'), 1);
  });

  it('scores prefix matches higher than word-boundary, mid-word, and haystack-only matches', () => {
    const prefix = scoreMatch('set', 'settings', 'settings preferences');
    const boundary = scoreMatch('set', 'open settings', 'open settings preferences');
    const midWord = scoreMatch('tin', 'settings', 'settings preferences');
    const haystackOnly = scoreMatch('ollama', 'open settings', 'open settings ollama local');

    assert.equal(prefix, 120);
    assert.equal(boundary, 95);
    assert.equal(midWord, 70);
    assert.equal(haystackOnly, 45);
    assert.ok(prefix > boundary && boundary > midWord && midWord > haystackOnly);
  });

  it('treats hyphen, slash, underscore, and dashes as word boundaries', () => {
    assert.equal(scoreMatch('aloud', 'read-aloud', 'read-aloud'), 95);
    assert.equal(scoreMatch('pair', 'language_pair', 'language_pair'), 95);
    assert.equal(scoreMatch('es', 'en/es', 'en/es'), 95);
  });

  it('sums scores across multiple whitespace-separated tokens', () => {
    const multi = scoreMatch('open ollama', 'open settings', 'open settings ollama');
    assert.equal(multi, 120 + 45);
  });

  it('falls back to fuzzy subsequence scoring when substring tokens miss', () => {
    const fuzzy = scoreMatch('oset', 'open settings', 'open settings');
    assert.ok(fuzzy > 0);
    assert.ok(fuzzy < 45);
  });

  it('returns 0 when query matches neither substrings nor subsequence', () => {
    assert.equal(scoreMatch('zzzz', 'open settings', 'open settings config'), 0);
    assert.equal(scoreMatch('open zzzz', 'open settings', 'open settings config'), 0);
  });
});
