import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  countSelectionWords,
  findMatchingLanguagePair,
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
  classifyJobTransition,
  collectJobStatusTransitions,
  isActiveJobStatus,
  isSettledJobStatus,
  mergePolledJob,
  targetLabelForJob,
} from '../../packages/ui/static/js/lib/job-status.js';
import {
  captureFocusedJobControl,
  clearJobCardCache,
  reconcileJobCards,
  restoreFocusedJobControl,
} from '../../packages/ui/static/js/lib/job-list-reconciler.js';
import { createPoller } from '../../packages/ui/static/js/lib/poller.js';
import { initImeTracking, isImeComposing } from '../../packages/ui/static/js/lib/dom.js';
import { bindOverlayFocus } from '../../packages/ui/static/js/lib/focus.js';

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
    assert.equal(countSelectionWords('東京に行ったとても楽しかった'), 10);
    assert.equal(countSelectionWords('a'.repeat(1200)), 240);
    // Hangul character fallback (Math.max(spaced.length, Math.floor(hangulChars / 2)))
    assert.equal(countSelectionWords('한국어 문장을 테스트합니다'), 6);
    assert.equal(countSelectionWords('한국어문장을테스트합니다'), 6);
  });

  it('scopes Intl.Segmenter strictly to unspaced-script tokens in mixed-script text', () => {
    const OrigSegmenter = Intl.Segmenter;
    const segmentedInputs = [];
    class SpySegmenter {
      constructor(locale, opts) {
        this._inner = new OrigSegmenter(locale, opts);
      }
      segment(input) {
        segmentedInputs.push(input);
        return this._inner.segment(input);
      }
    }
    try {
      Object.defineProperty(Intl, 'Segmenter', { value: SpySegmenter, configurable: true, writable: true });
      const mixed = 'Alpha beta gamma 東京に行ったとても楽しかった delta epsilon 中文测试';
      const total = countSelectionWords(mixed);
      // 5 spaced English words + 10 Japanese words + 2 Chinese words = 17
      assert.equal(total, 17);
      assert.deepEqual(segmentedInputs, ['東京に行ったとても楽しかった', '中文测试']);

      // Pure spaced text never invokes Intl.Segmenter
      segmentedInputs.length = 0;
      assert.equal(countSelectionWords('plain english words only'), 4);
      assert.deepEqual(segmentedInputs, []);
    } finally {
      Object.defineProperty(Intl, 'Segmenter', { value: OrigSegmenter, configurable: true, writable: true });
    }
  });

  it('finds matching language pairs via findMatchingLanguagePair', () => {
    const pairs = [
      { id: 'en-es', base: { code: 'en' }, target: { code: 'es' } },
      { id: 'fr-en', base: { code: 'fr' }, target: { code: 'en' } },
      { id: 'ja-es', base: { code: 'ja' }, target: { code: 'es' } },
      { id: 'fr-es', base: { code: 'fr' }, target: { code: 'es' } },
    ];
    // Already matches active base
    assert.equal(findMatchingLanguagePair('en-US', 'en', 'es', pairs), null);
    // Prefers keeping current target language (fr-es over fr-en)
    assert.equal(findMatchingLanguagePair('fr-CA', 'en', 'es', pairs)?.id, 'fr-es');
    // Falls back to first pair with detected base when target does not match
    assert.equal(findMatchingLanguagePair('ja', 'en', 'de', pairs)?.id, 'ja-es');
    // Unknown language returns null
    assert.equal(findMatchingLanguagePair('ko', 'en', 'es', pairs), null);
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

describe('job-status transitions & job-list-reconciler.js', () => {
  it('classifies single transitions and collects batch transitions', () => {
    assert.deepEqual(
      classifyJobTransition(null, { id: 'j1', status: 'running' }),
      { settled: false, justSettled: false, justStarted: true, notificationKind: 'started' },
    );
    assert.deepEqual(
      classifyJobTransition({ id: 'j1', status: 'running' }, { id: 'j1', status: 'done' }),
      { settled: true, justSettled: true, justStarted: false, notificationKind: 'done' },
    );
    assert.deepEqual(
      classifyJobTransition({ id: 'j1', status: 'done' }, { id: 'j1', status: 'done' }, { alreadyNotified: true }),
      { settled: true, justSettled: false, justStarted: false, notificationKind: null },
    );

    const init = collectJobStatusTransitions(
      new Map(),
      [{ id: 'j1', status: 'running' }],
      { initialized: false },
    );
    assert.equal(init.transitions.length, 0);
    assert.equal(init.nextStatuses.get('j1'), 'running');

    const step2 = collectJobStatusTransitions(
      init.nextStatuses,
      [
        { id: 'j1', status: 'done' },
        { id: 'j2', status: 'queued' },
      ],
      { initialized: true },
    );
    assert.deepEqual(
      step2.transitions.map((t) => `${t.job.id}:${t.kind}`),
      ['j1:done', 'j2:started'],
    );
  });

  it('reconciles job cards incrementally while preserving details open state and focus', () => {
    function makeNode(id, html, { detailsOpen = false } = {}) {
      let focused = false;
      const details = { open: detailsOpen };
      const cancelBtn = {
        dataset: { jobCancel: id },
        disabled: false,
        hidden: false,
        focus() {
          focused = true;
          fakeDoc.activeElement = cancelBtn;
        },
        closest(sel) {
          return sel === '[data-job-id]' ? card : null;
        },
      };
      const card = {
        dataset: { jobId: id },
        _html: html,
        parentNode: null,
        _details: details,
        _cancelBtn: cancelBtn,
        _isFocused: () => focused,
        querySelector(sel) {
          if (sel === '.job-details') return details;
          if (sel === '[data-job-cancel]' || sel.includes('[data-job-cancel]')) return cancelBtn;
          return null;
        },
        remove() {
          if (this.parentNode) {
            const idx = this.parentNode.children.indexOf(this);
            if (idx >= 0) this.parentNode.children.splice(idx, 1);
            this.parentNode = null;
          }
        },
      };
      return card;
    }

    const container = {
      children: [],
      innerHTML: '',
      contains(el) {
        return this.children.some((c) => c === el || c._cancelBtn === el);
      },
      appendChild(node) {
        node.parentNode = this;
        this.children.push(node);
      },
      replaceChild(nextNode, oldNode) {
        const idx = this.children.indexOf(oldNode);
        if (idx >= 0) {
          oldNode.parentNode = null;
          nextNode.parentNode = this;
          this.children[idx] = nextNode;
        }
      },
      insertBefore(node, refNode) {
        const existingIdx = this.children.indexOf(node);
        if (existingIdx >= 0) this.children.splice(existingIdx, 1);
        node.parentNode = this;
        if (!refNode) {
          this.children.push(node);
          return;
        }
        const refIdx = this.children.indexOf(refNode);
        if (refIdx >= 0) this.children.splice(refIdx, 0, node);
        else this.children.push(node);
      },
      replaceChildren() {
        this.children.forEach((c) => { c.parentNode = null; });
        this.children = [];
      },
    };

    const fakeDoc = {
      activeElement: null,
      createElement() {
        return {
          _html: '',
          firstElementChild: null,
          set innerHTML(val) {
            this._html = val;
            const match = val.match(/data-job-id="([^"]+)"/);
            this.firstElementChild = makeNode(match ? match[1] : 'x', val);
          },
        };
      },
    };

    reconcileJobCards(
      container,
      [{ id: 'j1', html: '<div data-job-id="j1">v1</div>', job: { id: 'j1', status: 'running' } }],
      { doc: fakeDoc },
    );
    assert.equal(container.children.length, 1);
    const firstCard = container.children[0];
    firstCard._details.open = true;
    fakeDoc.activeElement = firstCard._cancelBtn;

    // Identical HTML keeps same DOM node
    reconcileJobCards(
      container,
      [{ id: 'j1', html: '<div data-job-id="j1">v1</div>', job: { id: 'j1', status: 'running' } }],
      { doc: fakeDoc },
    );
    assert.equal(container.children[0], firstCard);

    // Changed HTML replaces node, retains details.open and restores focus to [data-job-cancel]
    reconcileJobCards(
      container,
      [{ id: 'j1', html: '<div data-job-id="j1">v2</div>', job: { id: 'j1', status: 'running' } }],
      { doc: fakeDoc },
    );
    assert.notEqual(container.children[0], firstCard);
    assert.equal(container.children[0]._details.open, true);
    assert.equal(container.children[0]._isFocused(), true);

    clearJobCardCache(container);
    reconcileJobCards(container, [], { doc: fakeDoc });
    assert.equal(container.children.length, 0);
  });

  it('captures and restores focus across all six interactive job control selectors', () => {
    const controls = [
      { selector: '[data-job-open]', makeEl: () => ({ dataset: { jobOpen: 'slug-1' }, tagName: 'BUTTON' }) },
      { selector: '[data-job-retry]', makeEl: () => ({ dataset: { jobRetry: 'j1' }, tagName: 'BUTTON' }) },
      { selector: '[data-job-paste]', makeEl: () => ({ dataset: { jobPaste: 'j1' }, tagName: 'BUTTON' }) },
      { selector: '[data-job-cancel]', makeEl: () => ({ dataset: { jobCancel: 'j1' }, tagName: 'BUTTON' }) },
      { selector: '[data-job-dismiss]', makeEl: () => ({ dataset: { jobDismiss: 'j1' }, tagName: 'BUTTON' }) },
      { selector: '.job-details summary', makeEl: () => ({ dataset: {}, tagName: 'SUMMARY' }) },
    ];

    for (const { selector, makeEl } of controls) {
      let restoredTarget = null;
      const control = {
        ...makeEl(),
        disabled: false,
        hidden: false,
        focus() { restoredTarget = selector; },
        closest(sel) { return sel === '[data-job-id]' ? card : null; },
      };
      const card = {
        dataset: { jobId: 'j1' },
        querySelector(sel) {
          return sel === selector ? control : null;
        },
      };
      const container = {
        children: [card],
        contains(el) { return el === card || el === control; },
      };
      const fakeDoc = { activeElement: control };

      const captured = captureFocusedJobControl(container, { doc: fakeDoc });
      assert.deepEqual(captured, { jobId: 'j1', selector, cardIndex: 0 });
      restoreFocusedJobControl(container, captured);
      assert.equal(restoredTarget, selector);
    }
  });
});

describe('dom.js isImeComposing and focus.js bindOverlayFocus IME guard', () => {
  function makeMockDoc() {
    const listeners = new Map();
    return {
      listeners,
      addEventListener(type, fn, capture) {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push({ fn, capture });
      },
      dispatch(type, event = {}) {
        for (const entry of listeners.get(type) || []) entry.fn(event);
      },
    };
  }

  it('detects standard composing flags, keyCode/which 229, and Process key even when document is undefined', () => {
    const prevDoc = globalThis.document;
    globalThis.document = undefined;
    try {
      assert.equal(isImeComposing(null), false);
      assert.equal(isImeComposing(undefined), false);
      assert.equal(isImeComposing('Enter'), false);
      assert.equal(isImeComposing({ key: 'Enter', isComposing: false, keyCode: 13 }), false);
      assert.equal(isImeComposing({ key: 'Escape', isComposing: false, keyCode: 27 }), false);
      assert.equal(isImeComposing({ key: 'Enter', isComposing: true }), true);
      assert.equal(isImeComposing({ key: 'Enter', keyCode: 229 }), true);
      assert.equal(isImeComposing({ key: 'Enter', which: 229 }), true);
      assert.equal(isImeComposing({ key: 'Process', isComposing: false }), true);
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it('handles mock document without addEventListener safely', () => {
    const prevDoc = globalThis.document;
    globalThis.document = {};
    try {
      assert.equal(isImeComposing({ key: 'Enter' }), false);
      assert.equal(isImeComposing({ key: 'Enter', isComposing: true }), true);
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it('tracks document compositionstart/compositionend idempotently and handles Safari post-compositionend Enter grace window', () => {
    const prevDoc = globalThis.document;
    const prevNow = Date.now;
    let fakeNow = 1000;
    Date.now = () => fakeNow;
    const doc = makeMockDoc();
    globalThis.document = doc;
    try {
      // Idempotent initialization attaches listeners only once
      initImeTracking(doc);
      initImeTracking(doc);
      assert.equal(isImeComposing({ key: 'Enter' }), false);
      assert.equal(doc.listeners.get('compositionstart')?.length, 1);
      assert.equal(doc.listeners.get('compositionend')?.length, 1);
      assert.equal(doc.listeners.get('compositionstart')[0].capture, true);

      // Active compositionstart blocks keydown even without event.isComposing
      doc.dispatch('compositionstart');
      assert.equal(isImeComposing({ key: 'Enter' }), true);
      assert.equal(isImeComposing({ key: 'Escape' }), true);
      assert.equal(isImeComposing({ key: 'ArrowDown' }), true);

      // Safari ordering: compositionend fires immediately before confirming Enter keydown
      doc.dispatch('compositionend');
      // Non-Enter keys right after compositionend are not blocked
      assert.equal(isImeComposing({ key: 'Escape' }), false);
      assert.equal(isImeComposing({ key: 'ArrowDown' }), false);

      // First confirming Enter within <= 30ms is treated as composing (and stays true for same event bubbling)
      fakeNow += 10;
      const safariConfirmEnter = { key: 'Enter', isComposing: false, keyCode: 13 };
      assert.equal(isImeComposing(safariConfirmEnter), true);
      assert.equal(isImeComposing(safariConfirmEnter), true);

      // A distinct second Enter press immediately after is NOT blocked
      const secondEnter = { key: 'Enter', isComposing: false, keyCode: 13 };
      assert.equal(isImeComposing(secondEnter), false);

      // An Enter fired after the 30ms grace window expires is NOT blocked
      doc.dispatch('compositionstart');
      doc.dispatch('compositionend');
      fakeNow += 31;
      assert.equal(isImeComposing({ key: 'Enter', isComposing: false, keyCode: 13 }), false);
    } finally {
      Date.now = prevNow;
      globalThis.document = prevDoc;
    }
  });

  it('guards bindOverlayFocus Escape callback during IME composition while preserving normal Escape and Tab trapping', () => {
    const prevDoc = globalThis.document;
    const doc = makeMockDoc();
    globalThis.document = doc;
    try {
      initImeTracking(doc);
      const listeners = new Map();
      let focused = false;
      const container = {
        hidden: false,
        focus() { focused = true; },
        querySelectorAll() { return []; },
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        removeEventListener(type, fn) {
          const list = listeners.get(type);
          if (list) listeners.set(type, list.filter((f) => f !== fn));
        },
        dispatch(type, event) {
          for (const fn of listeners.get(type) || []) fn(event);
        },
      };

      let escapeCount = 0;
      const cleanup = bindOverlayFocus(container, {
        onEscape: () => { escapeCount += 1; },
      });

      // Composing Escape via isComposing, keyCode 229, key Process, and active compositionstart
      container.dispatch('keydown', { key: 'Escape', isComposing: true });
      container.dispatch('keydown', { key: 'Escape', keyCode: 229 });
      container.dispatch('keydown', { key: 'Process' });
      doc.dispatch('compositionstart');
      container.dispatch('keydown', { key: 'Escape' });
      assert.equal(escapeCount, 0);
      doc.dispatch('compositionend');

      // Normal Tab trapping still works
      let tabPrevented = false;
      container.dispatch('keydown', { key: 'Tab', preventDefault() { tabPrevented = true; } });
      assert.equal(tabPrevented, true);
      assert.equal(focused, true);

      // Normal Escape invokes onEscape
      container.dispatch('keydown', { key: 'Escape', isComposing: false });
      assert.equal(escapeCount, 1);

      cleanup();
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it('confirm-action.js ignores Escape while IME is composing and disarms on normal Escape', async () => {
    const { bindConfirmAction } = await import('../../packages/ui/static/js/lib/confirm-action.js');
    const prevDoc = globalThis.document;
    const doc = makeMockDoc();
    doc.removeEventListener = (type, fn) => {
      const list = doc.listeners.get(type);
      if (list) doc.listeners.set(type, list.filter((entry) => entry.fn !== fn));
    };
    globalThis.document = doc;
    try {
      initImeTracking();
      const btnListeners = new Map();
      const button = {
        textContent: 'Remove',
        title: 'Remove item',
        dataset: {},
        isConnected: true,
        classList: {
          classes: new Set(),
          add(c) { this.classes.add(c); },
          remove(c) { this.classes.delete(c); },
        },
        getAttribute() { return 'Remove item'; },
        setAttribute() {},
        removeAttribute() {},
        addEventListener(type, fn) {
          if (!btnListeners.has(type)) btnListeners.set(type, []);
          btnListeners.get(type).push(fn);
        },
        removeEventListener(type, fn) {
          const list = btnListeners.get(type);
          if (list) btnListeners.set(type, list.filter((f) => f !== fn));
        },
      };

      const { destroy } = bindConfirmAction(button, {
        confirmText: 'Click again to remove',
        onConfirm: () => {},
      });

      // Arm the button
      for (const fn of btnListeners.get('click') || []) await fn({});
      assert.equal(button.dataset.armed, '1');

      // Composing Escape must NOT disarm
      let prevented = false;
      let stopped = false;
      doc.dispatch('keydown', {
        key: 'Escape',
        isComposing: true,
        preventDefault() { prevented = true; },
        stopPropagation() { stopped = true; },
      });
      assert.equal(button.dataset.armed, '1');
      assert.equal(prevented, false);
      assert.equal(stopped, false);

      // Normal Escape disarms cleanly
      doc.dispatch('keydown', {
        key: 'Escape',
        isComposing: false,
        preventDefault() { prevented = true; },
        stopPropagation() { stopped = true; },
      });
      assert.equal(button.dataset.armed, '0');
      assert.equal(prevented, true);
      assert.equal(stopped, true);

      destroy();
    } finally {
      globalThis.document = prevDoc;
    }
  });
});
