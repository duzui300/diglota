import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { renderJobCardHtml } from '../../packages/ui/static/js/lib/job-card.js';
import { mdInline, resolveReadingAidKind, resolveRubyAidKind } from '../../packages/ui/static/js/lib/markdown.js';
import { buildEntryBodyHtml, renderLookupFailure } from '../../packages/ui/static/js/components/lookup-entry-view.js';
import { createPopupStore } from '../../packages/extension/lib/popup-store.js';
import { createPopupJobsController } from '../../packages/extension/lib/popup-jobs.js';
import { ACTIONS } from '../../packages/extension/lib/contracts.js';
import {
  captureActiveTabTwoPhase,
  captureFullPage,
  probeActiveTab,
} from '../../packages/extension/lib/popup-capture-request.js';
import {
  bindOverlayFocus,
  setBackgroundInert,
} from '../../packages/ui/static/js/lib/focus.js';
import {
  createDomReaderPresenter,
  findWordAtCharIndex,
  resolveProgressCharIndex,
} from '../../packages/ui/static/js/lib/speech-presenter.js';
import {
  clearFieldError,
  extractPlainText,
  extractSelectionPlainText,
  hostOf,
  initImeTracking,
  isImeComposing,
  safeHttpUrl,
  scrollIntoViewRespectingMotion,
  setFieldError,
  shortenText,
} from '../../packages/ui/static/js/lib/dom.js';
import {
  cancelActiveAudio,
  getActiveAudioUrl,
  hasActiveAudio,
  hasSuspendedAudio,
  playAudioUrl,
  registerAudioPlayerCacheCheck,
  registerAudioPlayerPairGetter,
  resumeActiveAudio,
  setActiveAudioRate,
  stopActiveAudio,
  suspendActiveAudio,
} from '../../packages/ui/static/js/lib/speech-audio-player.js';
import {
  bindWeaveControls,
  renderWeaveControlsHtml,
} from '../../packages/ui/static/js/lib/weave-controls.js';
import {
  applyTtsPreset,
  formatBytes,
  renderStatusHtml,
  resolveTtsPresets,
  resolveTtsSamples,
  setupGuideHtml,
  TTS_PRESETS,
  updateVoicePairLabels,
  wireSetupCopyButtons,
} from '../../packages/ui/static/js/modals/settings-tts/presets.js';
import {
  bindLiveVoicesChanged,
  createVoiceProber,
  wireConnectionCheck,
  wireVoiceUtilityControls,
} from '../../packages/ui/static/js/modals/settings-tts/voice-controls.js';

function makeEl(id = '', opts = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set();
  return {
    id,
    nodeType: 1,
    tagName: (opts.tagName || 'DIV').toUpperCase(),
    hidden: Boolean(opts.hidden),
    disabled: false,
    innerHTML: '',
    textContent: opts.textContent || '',
    dataset: { ...(opts.dataset || {}) },
    style: {},
    children: [],
    childNodes: [],
    appendChild(child) {
      this.children.push(child);
      this.childNodes.push(child);
      return child;
    },
    insertBefore(child) {
      this.children.push(child);
      this.childNodes.push(child);
      return child;
    },
    remove() {},
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => (
        force === undefined
          ? (classes.has(c) ? classes.delete(c) : classes.add(c))
          : (force ? classes.add(c) : classes.delete(c))
      ),
      contains: (c) => classes.has(c),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener() {},
    async dispatch(type, ev = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: this, currentTarget: this, preventDefault() {}, stopPropagation() {}, ...ev });
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    focus() { this._focused = true; },
    contains() { return false; },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    getBoundingClientRect() { return { top: 20, left: 20, right: 120, bottom: 40, width: 100, height: 20 }; },
  };
}

describe('lib/job-card.js done diagnostics and warnings', () => {
  it('renders done job facts and diagnostic details (tokens, cache %, reused, anchors, spread, retention)', () => {
    const html = renderJobCardHtml({
      id: 'job-done-1',
      title: 'Spanish Coffee',
      status: 'done',
      result: {
        slug: 'spanish-coffee',
        words: 420,
        target_ratio: 0.48,
        level: 'B1',
        focus: ['café', 'tostar'],
        usage: { total_tokens: 12500, prompt_tokens: 10000, cached_tokens: 4000 },
        reused: 3,
        anchors: { vocab: false, grammar: false },
        spread: 0.52,
        retained: 0.82,
      },
    }, { targetLabel: 'Spanish' });

    assert.ok(html.includes('420 words'));
    assert.ok(html.includes('48% Spanish'));
    assert.ok(html.includes('2 focus phrases'));
    assert.ok(html.includes('40% cached'));
    assert.ok(html.includes('3 cached chunks reused'));
    assert.ok(html.includes('Post-reading notes could not be generated.'));
    assert.ok(html.includes('varies by 52 points'));
    assert.ok(html.includes('82% of source text retained'));
  });
});

describe('lib/markdown.js string options and reading aid fallbacks', () => {
  it('handles explicit aid strings, pair IDs, unknown strings, and fallback reading kinds', () => {
    assert.equal(resolveRubyAidKind('日本', 'にほん', 'ruby'), 'ruby');
    assert.equal(resolveRubyAidKind('test', 'aid', 'custom_aid'), 'custom_aid');
    assert.equal(resolveRubyAidKind('test', 'aid', 'not-a-pair!'), 'ruby');
    assert.equal(resolveRubyAidKind('test', 'aid', 123), 'ruby');
    assert.equal(resolveReadingAidKind('romanized', 'en-es'), 'reading');
    assert.equal(resolveReadingAidKind('12345', 'en-es'), 'ruby');
    assert.ok(mdInline('{日本|にほん}', 'furigana').includes('aid-furigana'));
  });
});

describe('components/lookup-entry-view.js failure rendering and repeat-lookup nudge', () => {
  it('renders lookup failure with detail and retry button and repeat-lookup nudge', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const pop = makeEl('popover');
    const popSub = makeEl('pop-sub');
    const popBody = makeEl('pop-body');
    const popActions = makeEl('pop-actions');
    const popRetry = makeEl('pop-retry');
    const liveAssertive = makeEl('live-assertive');
    const byId = new Map([
      ['#popover', pop],
      ['#pop-sub', popSub],
      ['#pop-body', popBody],
      ['#pop-actions', popActions],
      ['#pop-retry', popRetry],
      ['#live-assertive', liveAssertive],
    ]);
    globalThis.document = {
      body: makeEl('body'),
      querySelector: (sel) => byId.get(sel) || null,
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
    };
    globalThis.window = { scrollX: 0, scrollY: 0, innerWidth: 1024, innerHeight: 768 };

    try {
      let retried = false;
      renderLookupFailure(pop, { left: 10, right: 50, top: 10, bottom: 30, width: 40, height: 20 }, {
        message: 'Timeout',
        detail: 'Server busy',
        retryable: true,
        onRetry: () => { retried = true; },
      });
      assert.ok(popBody.innerHTML.includes('Timeout'));
      assert.ok(popBody.innerHTML.includes('Server busy'));
      await popRetry.dispatch('click');
      assert.equal(retried, true);

      const bodyHtml = buildEntryBodyHtml({
        looked_up_before: 4,
        gloss: 'house',
        ipa: '/kasa/',
      }, false);
      assert.ok(bodyHtml.includes('You have looked this up 4 times'));
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('views/stats.js lookup save and reset study data modal flows', () => {
  it('handles saving frequent lookups and resetting study data (success and error)', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevFetch = globalThis.fetch;

    const view = makeEl('view');
    const readerBar = makeEl('reader-bar');
    const modal = makeEl('modal', { hidden: true });
    const modalTitle = makeEl('modal-title');
    const modalBody = makeEl('modal-body');
    const resetGo = makeEl('reset-go');
    const resetCancel = makeEl('reset-cancel');
    const btnReset = makeEl('btn-reset');
    const toastEl = makeEl('toast');
    const duePill = makeEl('due-pill');
    const saveLookupBtn = makeEl('save-lookup', {
      dataset: {
        saveLookup: 'casa',
        term: 'casa',
        gloss: 'house',
        slug: 'demo',
        context: 'En la casa.',
      },
    });
    view.querySelectorAll = (sel) => (sel === '[data-save-lookup]' ? [saveLookupBtn] : []);

    const byId = new Map([
      ['#view', view],
      ['#reader-bar', readerBar],
      ['#modal', modal],
      ['#modal-title', modalTitle],
      ['#modal-body', modalBody],
      ['#reset-go', resetGo],
      ['#reset-cancel', resetCancel],
      ['#btn-reset', btnReset],
      ['#toast', toastEl],
      ['#due-pill', duePill],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.document = {
      activeElement: null,
      body: makeEl('body'),
      querySelector: (sel) => byId.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => byId.get(`#${id}`) || null,
      createElement: (tag) => makeEl(tag),
      addEventListener() {},
      removeEventListener() {},
    };
    globalThis.window = {
      dispatchEvent() { return true; },
      addEventListener() {},
      removeEventListener() {},
    };

    let failSave = false;
    let failReset = false;
    globalThis.fetch = async (url) => {
      const s = String(url);
      if (s.includes('/api/word/save')) {
        if (failSave) throw new Error('Save failed');
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ total: 12 }),
        };
      }
      if (s.includes('/api/reset')) {
        if (failReset) throw new Error('Reset failed');
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ cleared: { words: 5, reviews: 10 } }),
        };
      }
      if (s.includes('/api/stats')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({
            articles_total: 2,
            articles_started: 1,
            words_saved: 5,
            due_today: 2,
            stages: { new: 2, learning: 1, young: 1, mature: 1 },
            activity_30d: [],
            articles: [],
            frequent_lookups: [{ term: 'casa', lemma: 'casa', gloss: 'house', times: 3 }],
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({ due_count: 0 }),
      };
    };

    try {
      const waitFor = async (pred) => {
        for (let i = 0; i < 40; i += 1) {
          if (pred()) return;
          await new Promise((r) => setTimeout(r, 2));
        }
      };
      const { viewStats } = await import('../../packages/ui/static/js/views/stats.js');
      await viewStats();

      // Save lookup error then success
      failSave = true;
      await saveLookupBtn.dispatch('click');
      await new Promise((r) => setTimeout(r, 10));
      failSave = false;
      await saveLookupBtn.dispatch('click');
      await waitFor(() => saveLookupBtn.textContent === 'Saved');
      assert.equal(saveLookupBtn.textContent, 'Saved');

      // Open reset modal, test failure then success
      await btnReset.dispatch('click');
      failReset = true;
      await resetGo.dispatch('click');
      await waitFor(() => resetGo.textContent === 'Reset study data');
      assert.equal(resetGo.textContent, 'Reset study data');

      failReset = false;
      await resetGo.dispatch('click');
      await new Promise((r) => setTimeout(r, 15));
      await resetCancel.dispatch('click');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.fetch = prevFetch;
    }
  });
});

describe('extension/lib/popup-jobs.js click delegation', () => {
  it('delegates open, cancel, dismiss, retry, and paste buttons in jobs list', async () => {
    const store = createPopupStore();
    store.setBaseUrl('http://127.0.0.1:8787');
    const apiMock = async () => ({ job_id: 'job-2', id: 'job-2', status: 'queued', title: 'Demo' });
    store.setApi(apiMock);
    store.setJobs([
      {
        id: 'job-1',
        title: 'Demo',
        status: 'failed',
        retryable: true,
        baseUrl: 'http://127.0.0.1:8787',
        result: { slug: 'demo-slug' },
        source_url: 'https://example.com/demo',
        retry_params: { url: 'https://example.com/demo', level: 'B1', ratio: 0.3, weave: 'mixed' },
      },
    ]);

    const bgCalls = [];
    const pastePayloads = [];
    const jobsSection = makeEl('jobs-section', { hidden: true });
    const jobsList = makeEl('jobs-list');
    const jobsEmpty = makeEl('jobs-empty');
    const jobsBadge = makeEl('jobs-badge');
    const doc = {
      querySelector: (sel) => ({
        '#jobs-section': jobsSection,
        '#jobs-list': jobsList,
        '#jobs-empty': jobsEmpty,
        '#jobs-badge': jobsBadge,
      }[sel] || null),
      createElement: (tag) => {
        const el = makeEl(tag, { tagName: tag });
        el.firstElementChild = makeEl('div');
        return el;
      },
    };

    const ctrl = createPopupJobsController({
      doc,
      store,
      sendBg: async (msg) => {
        bgCalls.push(msg);
        return { ok: true, jobs: store.getJobs() };
      },
      createApiClientImpl: () => async () => ({ id: 'job-2', status: 'running', title: 'Demo' }),
      feedback: {
        announce() {},
        announceNow() {},
        announceOnce() {},
        clearAnnouncement() {},
        clearJobsError() {},
        showMessage() {},
        showJobsError() {},
      },
      onSwitchToPaste: async (payload) => { pastePayloads.push(payload); },
    });

    ctrl.renderJobs();

    const makeActionTarget = (matchSel, dataset) => ({
      dataset,
      closest(sel) {
        if (sel === matchSel) return this;
        if (sel === '[data-job-id]') return { dataset: { jobId: 'job-1' } };
        return null;
      },
    });

    await jobsList.dispatch('click', { target: makeActionTarget('[data-job-open]', { jobOpen: 'demo-slug' }) });
    await jobsList.dispatch('click', { target: makeActionTarget('[data-job-cancel]', { jobCancel: 'job-1' }) });
    await jobsList.dispatch('click', { target: makeActionTarget('[data-job-retry]', { jobRetry: 'job-1' }) });
    await jobsList.dispatch('click', { target: makeActionTarget('[data-job-paste]', { jobPaste: 'job-1' }) });
    await jobsList.dispatch('click', { target: makeActionTarget('[data-job-dismiss]', { jobDismiss: 'job-1' }) });

    // Click delegation handler invokes async handleJobsListClick without returning its promise
    for (let i = 0; i < 20 && !bgCalls.some((m) => m.action === ACTIONS.TRACK_JOB); i += 1) {
      await new Promise((r) => setImmediate(r));
    }

    assert.ok(bgCalls.some((m) => m.action === ACTIONS.OPEN_LESSON && m.slug === 'demo-slug'));
    assert.ok(bgCalls.some((m) => m.action === ACTIONS.CANCEL_JOB));
    assert.ok(bgCalls.some((m) => m.action === ACTIONS.TRACK_JOB));
    assert.ok(bgCalls.some((m) => m.action === ACTIONS.DISMISS_JOB));
    assert.equal(pastePayloads.length, 1);
  });
});

describe('extension/lib/popup-capture-request.js error and edge guards', () => {
  it('handles empty captures, script blocks, missing tabs, and unsupported URLs', async () => {
    const emptyChrome = { scripting: { executeScript: async () => [{ result: null }] } };
    assert.equal((await captureFullPage(emptyChrome, 1)).code, 'empty_capture');
    assert.equal((await probeActiveTab(emptyChrome, 1)).code, 'empty_capture');

    const throwingChrome = { scripting: { executeScript: async () => { throw new Error('Blocked'); } } };
    assert.equal((await captureFullPage(throwingChrome, 1)).code, 'script_blocked');
    assert.equal((await probeActiveTab(throwingChrome, 1)).code, 'script_blocked');

    const noTabChrome = { tabs: { query: async () => [] } };
    assert.equal((await captureActiveTabTwoPhase(noTabChrome)).code, 'no_tab');

    const internalChrome = { tabs: { query: async () => [{ id: 5, url: 'chrome://settings' }] } };
    assert.equal((await captureActiveTabTwoPhase(internalChrome)).code, 'unsupported_page');
  });
});

describe('lib/focus.js inert and focusout dismissal + lib/speech-presenter.js viewport bounds', () => {
  it('applies and removes inert/aria-hidden on siblings and dismisses overlay on focusout', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const modal = makeEl('modal');
    const inertSibling = { ...makeEl('app'), inert: false };
    const ariaSibling = makeEl('footer');
    const scriptEl = makeEl('script', { tagName: 'SCRIPT' });
    const toasts = makeEl('toasts');
    const body = makeEl('body');
    body.children = [modal, inertSibling, ariaSibling, scriptEl, toasts];

    const bar = makeEl('reader-bar');
    bar.getBoundingClientRect = () => ({ top: 0, bottom: 50, left: 0, right: 800, width: 800, height: 50 });
    const player = makeEl('read-player');
    player.getBoundingClientRect = () => ({ top: 700, bottom: 760, left: 0, right: 800, width: 800, height: 60 });

    globalThis.document = {
      body,
      querySelector: (sel) => ({ '#reader-bar': bar, '#read-player': player }[sel] || null),
      querySelectorAll: () => [],
    };
    globalThis.window = { innerHeight: 768, matchMedia: () => ({ matches: false }) };

    try {
      setBackgroundInert(modal, true);
      assert.equal(inertSibling.inert, true);
      assert.equal(ariaSibling.getAttribute('aria-hidden'), 'true');
      assert.equal(toasts.getAttribute('aria-hidden'), null);
      setBackgroundInert(modal, false);
      assert.equal(inertSibling.inert, false);
      assert.equal(ariaSibling.getAttribute('aria-hidden'), null);

      let dismissed = false;
      const unbind = bindOverlayFocus(modal, {
        dismissOnFocusOut: true,
        onDismiss: () => { dismissed = true; },
      });
      await modal.dispatch('focusout', { relatedTarget: inertSibling });
      assert.equal(dismissed, true);
      unbind();

      // speech-presenter.js helpers
      assert.equal(findWordAtCharIndex([{ start: 0, end: 4, el: 'w1' }], 99), null);
      assert.equal(
        resolveProgressCharIndex(10, 0.5, 1.0, [{ start: 0.2, end: 0.8, charIndex: 4 }]),
        4,
      );
      const presenter = createDomReaderPresenter();
      let scrolled = false;
      const offscreenSent = makeEl('sent');
      offscreenSent.getBoundingClientRect = () => ({ top: 800, bottom: 840, left: 0, right: 400, width: 400, height: 40 });
      offscreenSent.scrollIntoView = () => { scrolled = true; };
      presenter.scrollSentenceIntoView(offscreenSent);
      assert.equal(scrolled, true);

      const visibleSent = makeEl('sent-vis');
      let visibleScrolled = false;
      visibleSent.getBoundingClientRect = () => ({ top: 100, bottom: 140, left: 0, right: 400, width: 400, height: 40 });
      visibleSent.scrollIntoView = () => { visibleScrolled = true; };
      presenter.scrollSentenceIntoView(visibleSent);
      assert.equal(visibleScrolled, false);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('lib/dom.js field errors, text extraction, motion, and IME tracking', () => {
  it('sets and clears field errors, extracts plain/selection text, respects reduced motion, and tracks IME', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;

    const docListeners = new Map();
    const fakeDoc = {
      body: makeEl('body'),
      getElementById: () => makeEl('live'),
      createElement: (tag) => {
        const el = makeEl(tag);
        el.cloneNode = () => ({
          textContent: 'Hola mundo',
          querySelectorAll: () => [{ remove() {} }],
        });
        return el;
      },
      addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, []);
        docListeners.get(type).push(fn);
      },
      removeEventListener() {},
    };
    globalThis.document = fakeDoc;
    globalThis.window = {
      matchMedia: (q) => ({ matches: q.includes('prefers-reduced-motion') }),
    };

    try {
      assert.equal(safeHttpUrl('https://example.com/a'), 'https://example.com/a');
      assert.equal(safeHttpUrl('javascript:alert(1)'), '');
      assert.equal(safeHttpUrl('not a url'), '');
      assert.equal(shortenText('hello world friend', 12), 'hello world…');
      assert.equal(hostOf('https://www.example.com/path'), 'example.com');
      assert.equal(hostOf('bad-url'), 'bad-url');

      assert.equal(extractPlainText('  hello   world  '), 'hello world');
      assert.equal(extractPlainText({ nodeType: 3, textContent: '  hi  ' }), 'hi');
      assert.equal(extractPlainText({ nodeType: 1, textContent: '  plain  ' }), 'plain');
      assert.equal(extractSelectionPlainText({
        rangeCount: 1,
        getRangeAt: () => ({ cloneContents: () => ({ textContent: 'Hola' }) }),
        toString: () => 'fallback',
      }), 'Hola mundo');
      assert.equal(extractSelectionPlainText({
        rangeCount: 1,
        getRangeAt: () => { throw new Error('range fail'); },
        toString: () => '  fallback text  ',
      }), 'fallback text');

      let scrollOpt = null;
      scrollIntoViewRespectingMotion({ scrollIntoView: (o) => { scrollOpt = o; } }, { behavior: 'smooth' });
      assert.equal(scrollOpt.behavior, 'auto');

      // Field error with className fallback (no classList)
      const field = makeEl('url-input', { tagName: 'INPUT' });
      field.setAttribute('aria-describedby', 'existing-hint');
      const errEl = { id: 'url-err', className: 'msg', textContent: '', hidden: true };
      setFieldError(field, errEl, 'Invalid URL', { errorClass: 'is-err', politeness: null });
      assert.equal(field.getAttribute('aria-invalid'), 'true');
      assert.equal(field.getAttribute('aria-describedby'), 'existing-hint url-err');
      assert.ok(errEl.className.includes('is-err'));
      assert.equal(field._focused, true);

      // Re-setting replaces listeners, then input auto-clears
      setFieldError(field, errEl, 'Still invalid', { errorClass: 'is-err', politeness: null });
      await field.dispatch('input');
      assert.equal(field.getAttribute('aria-invalid'), null);
      assert.equal(field.getAttribute('aria-describedby'), 'existing-hint');
      assert.equal(errEl.hidden, true);
      assert.equal(errEl.className, 'msg');

      // Clear when no other describedby tokens remain
      const field2 = makeEl('f2', { tagName: 'INPUT' });
      const err2 = makeEl('err2');
      setFieldError(field2, err2, 'Err', { errorClass: ['a', 'b'], politeness: null });
      clearFieldError(field2, err2, { clearClasses: ['a', 'b'] });
      assert.equal(field2.getAttribute('aria-describedby'), null);

      // IME tracking
      initImeTracking(fakeDoc);
      assert.equal(isImeComposing({ key: 'Process' }), true);
      assert.equal(isImeComposing({ keyCode: 229 }), true);
      for (const fn of docListeners.get('compositionstart') || []) fn();
      assert.equal(isImeComposing({ key: 'a' }), true);
      for (const fn of docListeners.get('compositionend') || []) fn();
      const enterEv = { key: 'Enter' };
      assert.equal(isImeComposing(enterEv), true);
      assert.equal(isImeComposing(enterEv), true);
      assert.equal(isImeComposing({ key: 'Enter' }), false);
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    }
  });
});

describe('lib/speech-audio-player.js lifecycle, suspend/resume, rate, and errors', () => {
  it('plays, reports progress, suspends, resumes, cancels, and handles autoplay/play errors', async () => {
    const prevAudio = globalThis.Audio;
    const prevRevoke = URL.revokeObjectURL;
    const revoked = [];
    URL.revokeObjectURL = (u) => revoked.push(u);

    let lastAudio = null;
    let playBehavior = 'ok';
    class FakeAudio {
      constructor(url) {
        this.src = url;
        this.playbackRate = 1;
        this.preservesPitch = false;
        this.mozPreservesPitch = false;
        this.webkitPreservesPitch = false;
        this.currentTime = 0.5;
        this.duration = 2.0;
        this.paused = false;
        lastAudio = this;
      }
      pause() { this.paused = true; }
      play() {
        this.paused = false;
        if (playBehavior === 'autoplay') {
          return Promise.reject(Object.assign(new Error('NotAllowedError'), { name: 'NotAllowedError' }));
        }
        if (playBehavior === 'reject') {
          return Promise.reject(new Error('decode failed'));
        }
        if (playBehavior === 'throw') {
          throw new Error('sync play failure');
        }
        return Promise.resolve();
      }
    }
    globalThis.Audio = FakeAudio;

    try {
      registerAudioPlayerPairGetter(() => 'en-es');
      registerAudioPlayerCacheCheck((u) => u === 'blob:cached');

      assert.deepEqual(await playAudioUrl('blob:canceled', () => false), { status: 'canceled' });

      const progressCalls = [];
      const p1 = playAudioUrl('blob:one', () => true, {
        role: 'base',
        rateMultiplier: 1.2,
        onProgress: (ct, dur) => progressCalls.push([ct, dur]),
      });
      assert.equal(getActiveAudioUrl(), 'blob:one');
      assert.equal(hasActiveAudio(), true);
      assert.equal(setActiveAudioRate(1.1), true);
      lastAudio.ontimeupdate();
      assert.deepEqual(progressCalls, [[0.5, 2.0]]);

      assert.equal(suspendActiveAudio(), true);
      assert.equal(hasSuspendedAudio(), true);
      assert.equal(await resumeActiveAudio(0.9), true);
      assert.equal(hasActiveAudio(), true);

      lastAudio.onended();
      assert.deepEqual(await p1, { status: 'ok' });

      // Cancel active audio + revoke uncached URL
      const p2 = playAudioUrl('blob:two', () => true);
      cancelActiveAudio();
      assert.deepEqual(await p2, { status: 'canceled' });
      assert.ok(revoked.includes('blob:two'));

      // Cached URL is not revoked on stop
      const p3 = playAudioUrl('blob:cached', () => true);
      lastAudio.onerror();
      assert.deepEqual(await p3, { status: 'error', error: 'audio-playback-failed' });
      stopActiveAudio();
      assert.equal(revoked.includes('blob:cached'), false);

      // Autoplay blocked
      playBehavior = 'autoplay';
      const pAuto = await playAudioUrl('blob:auto', () => true);
      assert.equal(pAuto.status, 'autoplay-blocked');

      // Async reject
      playBehavior = 'reject';
      const pRej = await playAudioUrl('blob:rej', () => true);
      assert.equal(pRej.status, 'error');

      // Sync throw
      playBehavior = 'throw';
      const pThrow = await playAudioUrl('blob:throw', () => true);
      assert.equal(pThrow.status, 'error');
    } finally {
      stopActiveAudio();
      globalThis.Audio = prevAudio;
      URL.revokeObjectURL = prevRevoke;
    }
  });
});

describe('lib/weave-controls.js rendering and interactive bindings', () => {
  it('renders weave controls HTML and handles level, amount, weave, and slider events', async () => {
    const prevDoc = globalThis.document;
    globalThis.document = {
      body: makeEl('body'),
      getElementById: () => makeEl('live'),
    };
    try {
      const options = {
        default_level: 'A2',
        min_ratio: 0.15,
        max_ratio: 0.75,
        levels: [
          { code: 'A1', name: 'Beginner', suggested_ratio: 0.25, grammar: 'Present tense' },
          { code: 'A2', name: 'Elementary', suggested_ratio: 0.4, grammar: 'Past tense' },
        ],
        amounts: [
          { label: 'Light', ratio: 0.25, note: '25% target' },
          { label: 'Balanced', ratio: 0.4, note: '40% target' },
        ],
        weaves: [
          { code: 'mixed', name: 'Mixed', blurb: 'Blend words', example: 'The **casa** (*house*)' },
          { code: 'sentences', name: 'Sentences', blurb: 'Full sentences', example: '**Hola** (*hello*)' },
        ],
      };
      const choice = { level: 'UNKNOWN', ratio: 0.3, weave: 'mixed' };
      const html = renderWeaveControlsHtml(options, choice, { targetLabel: 'Spanish', targetLang: 'es' });
      assert.ok(html.includes('Present tense') || html.includes('Past tense'));
      assert.ok(html.includes('<strong lang="es">casa</strong>'));

      const levelA1 = makeEl('lvl-a1', { dataset: { level: 'A1' } });
      const levelA2 = makeEl('lvl-a2', { dataset: { level: 'A2' } });
      const amtLight = makeEl('amt-light', { dataset: { amount: '0.25' } });
      const amtBal = makeEl('amt-bal', { dataset: { amount: '0.4' } });
      const weaveMixed = makeEl('w-mix', { dataset: { weave: 'mixed' } });
      const weaveSent = makeEl('w-sent', { dataset: { weave: 'sentences' } });
      const levelChips = makeEl('level-chips');
      const amountChips = makeEl('amount-chips');
      const weaveChips = makeEl('weave-chips');
      const levelHint = makeEl('level-hint');
      const amountHint = makeEl('amount-hint');
      const weaveBlurb = makeEl('weave-blurb');
      const weaveExample = makeEl('weave-example');
      const ratioValue = makeEl('ratio-value');
      const slider = makeEl('import-ratio', { tagName: 'INPUT' });
      slider.value = '40';
      const previewBox = makeEl('import-preview');

      const root = {
        querySelector: (sel) => ({
          '#level-chips': levelChips,
          '#amount-chips': amountChips,
          '#weave-chips': weaveChips,
          '#level-hint': levelHint,
          '#amount-hint': amountHint,
          '#weave-blurb': weaveBlurb,
          '#weave-example': weaveExample,
          '#ratio-value': ratioValue,
          '#import-ratio': slider,
          '#import-preview': previewBox,
        }[sel] || null),
        querySelectorAll: (sel) => ({
          '[data-level]': [levelA1, levelA2],
          '[data-amount]': [amtLight, amtBal],
          '[data-weave]': [weaveMixed, weaveSent],
        }[sel] || []),
      };

      let changes = 0;
      let failPreview = false;
      const bound = bindWeaveControls(root, options, choice, {
        targetLang: 'es',
        fetchPreview: async () => {
          if (failPreview) throw new Error('preview err');
          return { description: 'About 40% Spanish', ratio: choice.ratio };
        },
        onChange: () => { changes += 1; },
      });

      await levelA1.dispatch('focus');
      assert.equal(levelHint.textContent, 'Present tense');
      await levelA1.dispatch('click');
      assert.equal(choice.level, 'A1');
      await levelChips.dispatch('focusout', { relatedTarget: null });

      await amtBal.dispatch('focus');
      await amtBal.dispatch('click');
      assert.equal(choice.ratio, 0.4);
      await amountChips.dispatch('focusout', { relatedTarget: null });

      await weaveSent.dispatch('focus');
      await weaveSent.dispatch('click');
      assert.equal(choice.weave, 'sentences');
      assert.ok(weaveExample.innerHTML.includes('Hola'));
      await weaveChips.dispatch('focusout', { relatedTarget: null });

      slider.value = '55';
      await slider.dispatch('input');
      assert.equal(ratioValue.textContent, '55%');
      await slider.dispatch('change');
      assert.ok(changes >= 4);

      failPreview = true;
      await bound.refresh({ announceUpdate: true });
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe('modals/settings-tts/presets.js and voice-controls.js', () => {
  it('renders TTS statuses, wires setup copy buttons, applies presets, and handles voice utility controls', async () => {
    const prevDoc = globalThis.document;
    const prevWin = globalThis.window;
    const prevNav = globalThis.navigator;
    const prevFetch = globalThis.fetch;
    const prevWorker = globalThis.Worker;
    globalThis.Worker = class {};

    const setupSlot = makeEl('settings-tts-setup-slot');
    const copyBtn = makeEl('copy-0', { dataset: { copyCmd: '0' }, textContent: 'Copy' });
    setupSlot.querySelectorAll = (sel) => (sel === '[data-copy-cmd]' ? [copyBtn] : []);

    const fieldsEl = makeEl('settings-tts-endpoint-fields');
    const neuralPanel = makeEl('settings-tts-browser-neural-panel');
    const fallbackEl = makeEl('settings-tts-neural-fallback');
    const browserPresetBtn = makeEl('preset-browser');
    const refreshBtn = makeEl('settings-tts-refresh-voices');
    const checkBtn = makeEl('settings-tts-check-connection');
    const browserOpts = makeEl('settings-tts-browser-options');
    const urlInput = makeEl('set-tts-base-url', { tagName: 'INPUT' });
    urlInput.value = '';
    const modelInput = makeEl('set-tts-model', { tagName: 'INPUT' });
    modelInput.value = '';
    const keyInput = makeEl('set-tts-key', { tagName: 'INPUT' });
    keyInput.value = '';
    const testResult = makeEl('settings-tts-test-result');
    const preferOnline = makeEl('set-tts-prefer-online', { tagName: 'INPUT' });
    preferOnline.checked = true;
    const clearCacheBtn = makeEl('settings-tts-cache-clear');
    const cacheInfo = makeEl('settings-tts-cache-info');
    const targetLabel = makeEl('set-tts-target-voice-label');
    const baseLabel = makeEl('set-tts-base-voice-label');
    const targetSel = makeEl('set-tts-target-voice');
    targetSel.isConnected = true;
    const baseSel = makeEl('set-tts-base-voice');
    const previewTarget = makeEl('settings-tts-preview-target');
    const previewBase = makeEl('settings-tts-preview-base');
    const toastEl = makeEl('toast');

    const bySel = new Map([
      ['#settings-tts-setup-slot', setupSlot],
      ['#settings-tts-endpoint-fields', fieldsEl],
      ['#settings-tts-browser-neural-panel', neuralPanel],
      ['#settings-tts-neural-fallback', fallbackEl],
      ['#settings-tts-presets [data-tts-preset="kokoro"]', browserPresetBtn],
      ['#settings-tts-presets [data-tts-preset="browser"]', browserPresetBtn],
      ['#settings-tts-refresh-voices', refreshBtn],
      ['#settings-tts-check-connection', checkBtn],
      ['#settings-tts-browser-options', browserOpts],
      ['#set-tts-base-url', urlInput],
      ['#set-tts-model', modelInput],
      ['#set-tts-key', keyInput],
      ['#settings-tts-test-result', testResult],
      ['#set-tts-prefer-online', preferOnline],
      ['#settings-tts-cache-clear', clearCacheBtn],
      ['#settings-tts-cache-info', cacheInfo],
      ['#set-tts-target-voice-label', targetLabel],
      ['#set-tts-base-voice-label', baseLabel],
      ['#set-tts-target-voice', targetSel],
      ['#set-tts-base-voice', baseSel],
      ['#settings-tts-preview-target', previewTarget],
      ['#settings-tts-preview-base', previewBase],
      ['#toast', toastEl],
      ['#live-polite', makeEl('live-polite')],
      ['#live-assertive', makeEl('live-assertive')],
    ]);

    globalThis.document = {
      activeElement: fallbackEl,
      body: makeEl('body'),
      querySelector: (sel) => bySel.get(sel) || null,
      querySelectorAll: () => [],
      getElementById: (id) => bySel.get(`#${id}`) || null,
    };
    let synthListener = null;
    globalThis.window = {
      speechSynthesis: {
        getVoices: () => [{ name: 'Mock Voice', lang: 'es-ES', localService: true }],
        addEventListener: (_t, fn) => { synthListener = fn; },
        removeEventListener: () => {},
      },
    };
    let clipboardFail = false;
    const copied = [];
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {
        clipboard: {
          writeText: async (text) => {
            if (clipboardFail) throw new Error('denied');
            copied.push(text);
          },
        },
      },
    });
    let probeShouldFail = false;
    globalThis.fetch = async (url) => {
      const s = String(url);
      if (s.includes('/api/tts/voices/probe')) {
        if (probeShouldFail) throw new Error('offline');
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({
            provider: 'kokoro',
            ready: true,
            reachable: true,
            latency_ms: 42,
            voices: [{ id: 'af_heart', name: 'Heart', lang: 'en-US' }],
          }),
        };
      }
      if (s.includes('/api/tts/cache/clear')) {
        return {
          ok: true,
          status: 200,
          headers: { get: () => 'application/json' },
          text: async () => JSON.stringify({ cleared_files: 3 }),
        };
      }
      return {
        ok: true,
        status: 200,
        headers: { get: () => 'application/json' },
        text: async () => JSON.stringify({}),
      };
    };

    try {
      assert.equal(formatBytes(512), '512 B');
      assert.equal(formatBytes(2048), '2.0 KB');
      assert.equal(formatBytes(2 * 1024 * 1024), '2.0 MB');
      assert.equal(resolveTtsPresets({}).length, TTS_PRESETS.length);
      assert.ok(resolveTtsSamples({ samples: { nl: 'Hallo' } }).nl === 'Hallo');
      assert.ok(renderStatusHtml('browser').includes('Browser Web Speech'));
      assert.ok(renderStatusHtml('browser_neural', { neuralState: { status: 'downloading', progress: 50 } }).includes('50%'));
      assert.ok(renderStatusHtml('browser_neural', { neuralState: { status: 'ready', cached: true, device: 'webgpu' } }).includes('WEBGPU'));
      assert.ok(renderStatusHtml('browser_neural', { neuralState: { status: 'error' } }).includes('Download failed'));
      assert.ok(renderStatusHtml('kokoro', { checking: true }).includes('Checking'));
      assert.ok(renderStatusHtml('kokoro', { tts: { ready: false } }).includes('Incomplete'));
      assert.ok(renderStatusHtml('kokoro', { tts: { ready: true }, probe: { ready: true, reachable: false } }).includes('Unreachable'));
      assert.ok(renderStatusHtml('kokoro', { tts: { ready: true, model: 'kokoro' }, probe: { ready: true, reachable: true, latency_ms: 25 } }).includes('25 ms'));
      assert.ok(setupGuideHtml('kokoro').includes('Docker'));
      assert.equal(setupGuideHtml('browser'), '');

      wireSetupCopyButtons('kokoro');
      await copyBtn.dispatch('click');
      assert.equal(copied.length, 1);
      clipboardFail = true;
      await copyBtn.dispatch('click');

      applyTtsPreset(TTS_PRESETS[2], new Set(['kokoro']), 'en-es');
      assert.equal(urlInput.value, 'http://localhost:8880/v1');
      applyTtsPreset(TTS_PRESETS[0], new Set(['kokoro']), 'en-es');
      assert.equal(urlInput.value, '');
      updateVoicePairLabels('en-es');
      assert.ok(targetLabel.textContent.includes('voice'));

      // voice-controls.js
      let selectedProvider = 'kokoro';
      let syncCount = 0;
      const prober = createVoiceProber({
        tts: { provider: 'kokoro' },
        initialPayload: { voices: [] },
        getSelectedProvider: () => selectedProvider,
        getCurrentPair: () => 'en-es',
        syncStatusChip: () => { syncCount += 1; },
      });
      urlInput.value = 'http://localhost:8880/v1';
      wireConnectionCheck({
        getSelectedProvider: () => selectedProvider,
        probeCandidateVoices: prober.probeCandidateVoices,
        ttsTestResult: testResult,
      });
      await checkBtn.dispatch('click');
      assert.ok(testResult.textContent.includes('Connected'));
      probeShouldFail = true;
      await checkBtn.dispatch('click');
      assert.ok(testResult.textContent.includes('offline'));
      assert.ok(syncCount >= 2);

      let voicesChangedCalls = 0;
      let disconnected = false;
      const liveBinding = bindLiveVoicesChanged({
        targetSel,
        getSelectedProvider: () => 'browser',
        getCurrentPair: () => 'en-es',
        getRemoteVoices: () => [],
        onBrowserVoicesChanged: () => { voicesChangedCalls += 1; },
        onDisconnect: () => { disconnected = true; },
      });
      synthListener();
      assert.equal(voicesChangedCalls, 1);
      targetSel.isConnected = false;
      synthListener();
      assert.equal(disconnected, true);
      liveBinding.unbind();

      selectedProvider = 'browser';
      wireVoiceUtilityControls({
        tts: { provider: 'browser' },
        getSelectedProvider: () => selectedProvider,
        getCurrentPair: () => 'en-es',
        getRemoteVoices: () => [],
        ttsTestResult: testResult,
      });
      preferOnline.checked = false;
      await preferOnline.dispatch('change');
      await refreshBtn.dispatch('click');
      await clearCacheBtn.dispatch('click');
      assert.equal(cacheInfo.textContent, '0 clips (0 B)');
    } finally {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.Worker = prevWorker;
      Object.defineProperty(globalThis, 'navigator', { configurable: true, value: prevNav });
      globalThis.fetch = prevFetch;
    }
  });
});
