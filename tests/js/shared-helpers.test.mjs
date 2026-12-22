import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  countSelectionWords,
  primaryLangSubtag,
} from '../../packages/ui/static/js/lib/text-utils.js';
import {
  THEMES,
  THEME_LABELS,
  THEME_STORAGE_KEY,
  applyThemeToDocument,
  isValidTheme,
  nextTheme,
  normalizeTheme,
  resolveTheme,
} from '../../packages/ui/static/js/lib/theme.js';
import {
  buildSettledJobNotification,
  isActiveJobStatus,
  isSettledJobStatus,
  mergePolledJob,
  targetLabelForJob,
} from '../../packages/ui/static/js/lib/job-status.js';
import { createPoller } from '../../packages/ui/static/js/lib/poller.js';

describe('text-utils.js', () => {
  it('normalizes BCP-47 tags via primaryLangSubtag', () => {
    assert.equal(primaryLangSubtag('es-MX'), 'es');
    assert.equal(primaryLangSubtag('  pt_BR '), 'pt');
    assert.equal(primaryLangSubtag('JA'), 'ja');
    assert.equal(primaryLangSubtag(''), '');
    assert.equal(primaryLangSubtag(null), '');
  });

  it('counts words across spaced prose, CJK/Hangul, and long unspaced tokens', () => {
    assert.equal(countSelectionWords(''), 0);
    assert.equal(countSelectionWords('   '), 0);
    assert.equal(countSelectionWords('one two three four'), 4);
    assert.equal(countSelectionWords('東京に行ったとても楽しかった'), 7);
    assert.equal(countSelectionWords('a'.repeat(1200)), 240);
  });
});

describe('theme.js', () => {
  it('validates, normalizes, cycles, and resolves themes', () => {
    assert.deepEqual(THEMES, ['paper', 'sepia', 'night']);
    assert.equal(THEME_STORAGE_KEY, 'diglota.theme');
    assert.equal(THEME_LABELS.night, 'Night');

    assert.equal(isValidTheme('paper'), true);
    assert.equal(isValidTheme('sepia'), true);
    assert.equal(isValidTheme('night'), true);
    assert.equal(isValidTheme('neon'), false);

    assert.equal(normalizeTheme('sepia'), 'sepia');
    assert.equal(normalizeTheme('invalid'), 'paper');
    assert.equal(normalizeTheme('invalid', 'night'), 'night');

    assert.equal(nextTheme('paper'), 'sepia');
    assert.equal(nextTheme('sepia'), 'night');
    assert.equal(nextTheme('night'), 'paper');

    const darkWin = { matchMedia: () => ({ matches: true }) };
    const lightWin = { matchMedia: () => ({ matches: false }) };
    assert.equal(resolveTheme('sepia', darkWin), 'sepia');
    assert.equal(resolveTheme(undefined, darkWin), 'night');
    assert.equal(resolveTheme(undefined, lightWin), 'paper');

    const fakeDoc = { documentElement: { dataset: {} } };
    assert.equal(applyThemeToDocument('night', fakeDoc), 'night');
    assert.equal(fakeDoc.documentElement.dataset.theme, 'night');
    assert.equal(applyThemeToDocument('bogus', fakeDoc), 'paper');
    assert.equal(fakeDoc.documentElement.dataset.theme, 'paper');
  });
});

describe('job-status.js', () => {
  it('classifies active and settled job statuses and resolves target labels', () => {
    assert.equal(isActiveJobStatus('queued'), true);
    assert.equal(isActiveJobStatus('running'), true);
    assert.equal(isActiveJobStatus('done'), false);

    assert.equal(isSettledJobStatus('done'), true);
    assert.equal(isSettledJobStatus('failed'), true);
    assert.equal(isSettledJobStatus('cancelled'), true);
    assert.equal(isSettledJobStatus('running'), false);

    const pairs = [
      { id: 'en-fr', target: { name: 'French' } },
      { id: 'en-ja', target_name: 'Japanese' },
    ];
    assert.equal(
      targetLabelForJob({ result: { language_pair: 'en-fr' } }, { pairs, fallback: 'Spanish' }),
      'French',
    );
    assert.equal(
      targetLabelForJob({ language_pair: 'en-ja' }, { pairs, fallback: 'Spanish' }),
      'Japanese',
    );
    assert.equal(
      targetLabelForJob({ targetLabel: 'Korean' }, { pairs, fallback: 'Spanish' }),
      'Korean',
    );
    assert.equal(
      targetLabelForJob(null, { pairs, fallback: 'Spanish' }),
      'Spanish',
    );
  });

  it('merges polled job outcomes and builds settled notifications', () => {
    const active = { id: 'j1', status: 'running', title: 'Essay', baseUrl: 'http://127.0.0.1:8787', targetLabel: 'Spanish' };
    assert.equal(mergePolledJob(active, null), active);

    const expired = mergePolledJob(active, { ok: false, expired: true, baseUrl: 'http://127.0.0.1:8787' });
    assert.equal(expired.status, 'cancelled');
    assert.match(expired.error, /expired/i);

    const merged = mergePolledJob(active, {
      ok: true,
      fresh: { id: 'j1', status: 'done', title: 'Essay', result: { words: 250 } },
      baseUrl: 'http://127.0.0.1:8787',
    });
    assert.equal(merged.status, 'done');
    assert.equal(merged.targetLabel, 'Spanish');

    const doneNotif = buildSettledJobNotification(merged);
    assert.equal(doneNotif.badgeFlag, 'done');
    assert.equal(doneNotif.notification.id, 'diglota-job:j1');
    assert.match(doneNotif.notification.message, /250 words/);

    const failNotif = buildSettledJobNotification({ id: 'j2', status: 'failed', title: 'Bad', error: 'Boom' });
    assert.equal(failNotif.badgeFlag, 'failed');
    assert.equal(failNotif.notification.message, 'Boom');

    assert.equal(buildSettledJobNotification({ id: 'j3', status: 'cancelled', title: 'Stop' }), null);
  });
});

describe('poller.js', () => {
  it('enforces in-flight guards, error callbacks, and timer cleanup on stop', async () => {
    const timers = new Map();
    let nextTimerId = 1;
    const fakeSetTimeout = (fn, ms) => {
      const id = nextTimerId++;
      timers.set(id, { fn, ms });
      return id;
    };
    const fakeClearTimeout = (id) => {
      timers.delete(id);
    };

    let calls = 0;
    let releaseFirst;
    const errors = [];
    const poller = createPoller(
      async () => {
        calls += 1;
        if (calls === 1) {
          await new Promise((r) => { releaseFirst = r; });
        } else if (calls === 2) {
          throw new Error('transient');
        }
      },
      {
        intervalMs: 1500,
        immediate: true,
        onError: (err) => errors.push(err.message),
        setTimeoutImpl: fakeSetTimeout,
        clearTimeoutImpl: fakeClearTimeout,
      },
    );

    poller.start();
    poller.start(); // idempotent while active
    assert.equal(poller.isActive(), true);
    assert.equal(poller.isInFlight(), true);
    assert.equal(calls, 1);
    assert.equal(timers.size, 0);

    releaseFirst();
    await Promise.resolve();
    await Promise.resolve();
    assert.equal(poller.isInFlight(), false);
    assert.equal(timers.size, 1);

    // Trigger second tick (throws -> handled by onError, still reschedules).
    const [firstScheduled] = [...timers.entries()];
    timers.delete(firstScheduled[0]);
    firstScheduled[1].fn();
    await Promise.resolve();
    await Promise.resolve();
    assert.equal(calls, 2);
    assert.deepEqual(errors, ['transient']);
    assert.equal(timers.size, 1);

    // Stop clears pending timer and prevents further ticks.
    poller.stop();
    assert.equal(poller.isActive(), false);
    assert.equal(timers.size, 0);
  });
});
