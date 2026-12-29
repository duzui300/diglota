import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import {
  clearFieldError,
  resetAnnouncer,
  setFieldError,
} from '../../packages/ui/static/js/lib/dom.js';
import { setLangAttr } from '../../packages/ui/static/js/lib/text-utils.js';
import {
  bindWeaveControls,
  renderWeaveControlsHtml,
} from '../../packages/ui/static/js/lib/weave-controls.js';
import { renderJobCardHtml } from '../../packages/ui/static/js/lib/job-card.js';
import { createOptionsController } from '../../packages/extension/options.js';
import { createPopupController } from '../../packages/extension/popup.js';
import {
  buildDuplicateNoticeHtml,
  createPopupCaptureView,
} from '../../packages/extension/lib/popup-capture-view.js';
import { createPopupFeedback } from '../../packages/extension/lib/popup-feedback.js';

const REPO_ROOT = path.resolve('.');

function createMockElement(tag = 'div', id = '') {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      toggle: (n, force) => {
        if (force === undefined) {
          if (classes.has(n)) classes.delete(n);
          else classes.add(n);
        } else if (force) {
          classes.add(n);
        } else {
          classes.delete(n);
        }
      },
      contains: (n) => classes.has(n),
    },
    get className() {
      return [...classes].join(' ');
    },
    set className(val) {
      classes.clear();
      String(val || '').trim().split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type);
      if (list) listeners.set(type, list.filter((x) => x !== fn));
    },
    async trigger(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        await fn({ target: el, ...event });
      }
    },
    focus() { el._focused = true; },
    contains(other) { return other === el || el.children.some((c) => c.contains?.(other)); },
    closest: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    appendChild(child) {
      child.parentNode = el;
      el.children.push(child);
      return child;
    },
    scrollIntoView() {},
  };
  return el;
}

async function flushLiveRegion() {
  await new Promise((r) => setTimeout(r, 35));
}

function withLiveDocument(fn) {
  const prevDoc = globalThis.document;
  const polite = createMockElement('div', 'live-polite');
  const assertive = createMockElement('div', 'live-assertive');
  const byId = new Map([
    ['live-polite', polite],
    ['live-assertive', assertive],
  ]);
  const doc = {
    body: createMockElement('body'),
    activeElement: null,
    getElementById: (id) => byId.get(id) || null,
    createElement: (tag) => createMockElement(tag),
    querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
    querySelectorAll: () => [],
    addEventListener() {},
  };
  globalThis.document = doc;
  resetAnnouncer();
  return Promise.resolve()
    .then(() => fn({ doc, polite, assertive, byId }))
    .finally(() => {
      resetAnnouncer();
      globalThis.document = prevDoc;
    });
}

describe('Wave 48G: Shared live announcements & field error helpers', () => {
  it('setFieldError announces assertively by default, supports politeness opt-out, and clears error classes on edit', async () => {
    await withLiveDocument(async ({ assertive, polite }) => {
      const input = createMockElement('input', 'server-url');
      const status = createMockElement('div', 'status-msg');
      status.className = 'status err';

      setFieldError(input, status, 'Enter a valid local loopback URL.', {
        hideOnClear: false,
        clearClasses: 'err',
      });
      await flushLiveRegion();

      assert.equal(input.getAttribute('aria-invalid'), 'true');
      assert.equal(input.getAttribute('aria-describedby'), 'status-msg');
      assert.equal(assertive.textContent, 'Enter a valid local loopback URL.');
      assert.equal(status.classList.contains('err'), true);

      // Editing input clears aria-invalid, aria-describedby, and stale `err` class while keeping `status`
      await input.trigger('input');
      assert.equal(input.getAttribute('aria-invalid'), null);
      assert.equal(input.getAttribute('aria-describedby'), null);
      assert.equal(status.classList.contains('err'), false);
      assert.equal(status.classList.contains('status'), true);
      assert.equal(status.hidden, false);

      // Opt-out via politeness: null does not announce
      assertive.textContent = '';
      polite.textContent = '';
      setFieldError(input, status, 'Silent validation error', {
        politeness: null,
        errorClass: 'is-bad',
      });
      await flushLiveRegion();
      assert.equal(assertive.textContent, '');
      assert.equal(polite.textContent, '');
      assert.equal(status.classList.contains('is-bad'), true);

      clearFieldError(input, status, { errorClass: 'is-bad' });
      assert.equal(status.classList.contains('is-bad'), false);
    });
  });

  it('options.js announces invalid URL errors, clears stale err class on edit, and reports missing extension ID', async () => {
    await withLiveDocument(async ({ doc, assertive, byId }) => {
      const input = createMockElement('input', 'server-url');
      input.setAttribute('aria-describedby', 'server-url-help');
      input.value = 'https://evil.example.com';
      input.focus = () => { doc.activeElement = input; };
      const statusEl = createMockElement('div', 'status-msg');
      statusEl.className = 'status';
      const copyStatusEl = createMockElement('div', 'copy-status-msg');
      copyStatusEl.className = 'status';
      byId.set('server-url', input);
      byId.set('status-msg', statusEl);
      byId.set('copy-status-msg', copyStatusEl);

      const ctrl = createOptionsController({
        doc,
        chromeApi: {
          storage: { local: { async get() { return {}; }, async set() {} } },
          runtime: { id: '' },
        },
      });

      await ctrl.handleSave();
      await flushLiveRegion();
      assert.equal(doc.activeElement, input);
      assert.equal(input.getAttribute('aria-invalid'), 'true');
      assert.match(assertive.textContent, /local loopback URL/i);
      assert.equal(statusEl.classList.contains('err'), true);

      await input.trigger('input');
      assert.equal(input.getAttribute('aria-invalid'), null);
      assert.equal(input.getAttribute('aria-describedby'), 'server-url-help');
      assert.equal(statusEl.classList.contains('err'), false);

      // Missing extension ID reports visible and spoken error in #copy-status-msg
      assertive.textContent = '';
      await ctrl.handleCopyId();
      await flushLiveRegion();
      assert.match(copyStatusEl.textContent, /unavailable/i);
      assert.equal(copyStatusEl.classList.contains('err'), true);
      assert.match(assertive.textContent, /unavailable/i);
    });
  });

  it('weave-controls.js removes nested role=group, exposes inline aria-describedby hints, and announces preview only on user changes', async () => {
    const options = {
      default_level: 'A2',
      levels: [
        { code: 'A2', name: 'Elementary', grammar: 'Present and past basics', suggested_ratio: 0.3 },
        { code: 'B1', name: 'Intermediate', grammar: 'Subjunctive and clauses', suggested_ratio: 0.45 },
      ],
      amounts: [
        { label: 'Light', ratio: 0.2, note: 'Good for dense articles' },
        { label: 'Balanced', ratio: 0.3, note: 'Steady bilingual flow' },
      ],
      weaves: [
        { code: 'chunk', name: 'Phrases', blurb: 'Swap whole phrases', example: 'Read **el libro** (*the book*)' },
        { code: 'word', name: 'Words', blurb: 'Swap individual words', example: 'Read **libro** (*book*)' },
      ],
    };
    const choice = { level: 'A2', ratio: 0.3, weave: 'chunk' };
    const html = renderWeaveControlsHtml(options, choice, { targetLabel: 'Spanish', targetLang: 'es' });

    // No redundant role="group" on #level-chips or #weave-chips inside <fieldset>
    assert.match(html, /<div class="chips" id="level-chips">/);
    assert.match(html, /<div class="chips" id="weave-chips">/);
    assert.doesNotMatch(html, /id="level-chips"[^>]*role="group"/);
    assert.doesNotMatch(html, /id="weave-chips"[^>]*role="group"/);

    // No hover-only title attributes on level, amount, or weave buttons; inline hints linked via aria-describedby
    assert.doesNotMatch(html, /data-level="[^"]+"[^>]*title=/);
    assert.doesNotMatch(html, /data-amount="[^"]+"[^>]*title=/);
    assert.doesNotMatch(html, /data-weave="[^"]+"[^>]*title=/);
    assert.match(html, /id="level-hint"[^>]*>Present and past basics</);
    assert.match(html, /id="amount-hint"[^>]*>Steady bilingual flow</);
    assert.match(html, /aria-describedby="level-hint"/);
    assert.match(html, /aria-describedby="amount-hint"/);
    assert.match(html, /aria-describedby="weave-blurb"/);

    // #import-preview has no inline role="status" or aria-live="polite"
    assert.match(html, /<p class="import-preview" id="import-preview"><\/p>/);

    await withLiveDocument(async ({ polite }) => {
      const levelA2 = createMockElement('button');
      levelA2.dataset.level = 'A2';
      const levelB1 = createMockElement('button');
      levelB1.dataset.level = 'B1';
      const levelChips = createMockElement('div', 'level-chips');
      levelChips.appendChild(levelA2);
      levelChips.appendChild(levelB1);
      const levelHint = createMockElement('p', 'level-hint');

      const amtLight = createMockElement('button');
      amtLight.dataset.amount = '0.2';
      const amountChips = createMockElement('div', 'amount-chips');
      amountChips.appendChild(amtLight);
      const amountHint = createMockElement('p', 'amount-hint');

      const weaveChunk = createMockElement('button');
      weaveChunk.dataset.weave = 'chunk';
      const weaveWord = createMockElement('button');
      weaveWord.dataset.weave = 'word';
      const weaveChips = createMockElement('div', 'weave-chips');
      weaveChips.appendChild(weaveChunk);
      weaveChips.appendChild(weaveWord);
      const weaveBlurb = createMockElement('p', 'weave-blurb');
      const weaveExample = createMockElement('pre', 'weave-example');
      const previewBox = createMockElement('p', 'import-preview');
      const ratioVal = createMockElement('span', 'ratio-value');
      const slider = createMockElement('input', 'import-ratio');
      slider.value = '30';

      const root = {
        querySelector: (sel) => ({
          '#level-chips': levelChips,
          '#level-hint': levelHint,
          '#amount-chips': amountChips,
          '#amount-hint': amountHint,
          '#weave-chips': weaveChips,
          '#weave-blurb': weaveBlurb,
          '#weave-example': weaveExample,
          '#import-preview': previewBox,
          '#ratio-value': ratioVal,
          '#import-ratio': slider,
        }[sel] || null),
        querySelectorAll: (sel) => ({
          '[data-level]': [levelA2, levelB1],
          '[data-amount]': [amtLight],
          '[data-weave]': [weaveChunk, weaveWord],
        }[sel] || []),
      };

      bindWeaveControls(root, options, choice, {
        targetLang: 'es',
        initialPreview: { description: 'Initial boot description', ratio: 0.3 },
        fetchPreview: async ({ level }) => ({ description: `Preview for ${level}`, ratio: choice.ratio }),
      });
      await flushLiveRegion();

      // Initial mount / initialPreview does not fire unsolicited live-region chatter
      assert.equal(previewBox.textContent, 'Initial boot description');
      assert.equal(polite.textContent, '');

      // Focusing B1 updates #level-hint; focusout restores selected A2 grammar
      await levelB1.trigger('focus');
      assert.equal(levelHint.textContent, 'Subjunctive and clauses');
      await levelChips.trigger('focusout', { relatedTarget: null });
      assert.equal(levelHint.textContent, 'Present and past basics');

      // Focusing amount preset updates #amount-hint
      await amtLight.trigger('focus');
      assert.equal(amountHint.textContent, 'Good for dense articles');

      // Focusing weave chip updates #weave-blurb
      await weaveWord.trigger('focus');
      assert.equal(weaveBlurb.textContent, 'Swap individual words');

      // User-triggered click announces preview politely
      await levelB1.trigger('click');
      await flushLiveRegion();
      assert.equal(previewBox.textContent, 'Preview for B1');
      assert.equal(polite.textContent, 'Preview for B1');
    });
  });
});

describe('Wave 48G: Semantic job cards, lang propagation, and focus-safe popup controls', () => {
  it('setLangAttr normalizes BCP-47 subtags and omits indeterminate or invalid tags', () => {
    const el = createMockElement('p');
    assert.equal(setLangAttr(el, 'es-MX'), 'es');
    assert.equal(el.getAttribute('lang'), 'es');
    assert.equal(setLangAttr(el, 'pt_BR'), 'pt');
    assert.equal(el.getAttribute('lang'), 'pt');
    assert.equal(setLangAttr(el, 'und'), '');
    assert.equal(el.getAttribute('lang'), null);
    assert.equal(setLangAttr(el, ''), '');
    assert.equal(el.getAttribute('lang'), null);
  });

  it('renderJobCardHtml renders semantic li, h3 with untruncated title, no title tooltip, and BCP-47 lang', () => {
    const longTitle = 'A'.repeat(120) + ' Complete Title';
    const html = renderJobCardHtml(
      { id: 'j99', title: longTitle, status: 'done', elapsed: 12 },
      { titleLang: 'fr-CA' },
    );
    assert.match(html, /^<li class="job done"/);
    assert.match(html, /<\/li>$/);
    assert.match(html, new RegExp(`<h3 class="job-title" dir="auto" lang="fr"><bdi>${longTitle}</bdi></h3>`));
    assert.doesNotMatch(html, /<h3[^>]*title=/);

    const indeterminateHtml = renderJobCardHtml(
      { id: 'j100', title: 'Unknown Lang', status: 'queued', elapsed: 0 },
      { titleLang: 'und' },
    );
    assert.match(indeterminateHtml, /<h3 class="job-title" dir="auto"><bdi>Unknown Lang<\/bdi><\/h3>/);
  });

  it('buildDuplicateNoticeHtml and renderSelectionHint propagate lang and aria-disabled with polite hint announcement', () => {
    const dup = buildDuplicateNoticeHtml(
      { slug: 'le-monde', title: 'Le Monde' },
      'http://127.0.0.1:8787',
      { lang: 'fr-FR' },
    );
    assert.match(dup.html, /dir="auto" lang="fr" data-open-duplicate-lesson="le-monde"/);

    const announcements = [];
    const selBtn = createMockElement('button');
    selBtn.dataset.mode = 'selection';
    const hint = createMockElement('p', 'selection-hint');
    const modeChips = createMockElement('div', 'mode-chips');
    modeChips.querySelector = (s) => (s === '[data-mode="selection"]' ? selBtn : null);
    const doc = {
      querySelector: (s) => (s === '#mode-chips' ? modeChips : s === '#selection-hint' ? hint : null),
    };
    const view = createPopupCaptureView({
      doc,
      store: { getBaseUrl: () => '', getInspect: () => null },
      feedback: {
        announceOnce: (key, msg, opts) => announcements.push({ key, msg, opts }),
        clearAnnouncement: () => {},
      },
    });

    const hasSel = view.renderSelectionHint({ ok: true, selectionText: 'too short text', selectionCharCount: 14 });
    assert.equal(hasSel, false);
    assert.equal(selBtn.disabled, false);
    assert.equal(selBtn.getAttribute('aria-disabled'), 'true');
    assert.equal(selBtn.getAttribute('aria-describedby'), 'selection-hint');
    assert.equal(hint.hidden, false);
    assert.equal(announcements.length, 1);
    assert.equal(announcements[0].key, 'selection-hint');
    assert.equal(announcements[0].opts.politeness, 'polite');
  });

  it('popup-feedback syncSubmitButton preserves focus via aria-disabled and popup.js announces theme changes & runAsync errors', async () => {
    await withLiveDocument(async ({ doc, polite, assertive, byId }) => {
      for (const id of [
        'btn-theme', 'status-pill', 'status-text', 'status-sr', 'llm-warning',
        'btn-submit', 'submit-error', 'offline-panel', 'offline-title', 'offline-desc',
        'capture-section', 'weave-section', 'weave-controls-host', 'jobs-section', 'jobs-list',
        'jobs-error', 'btn-options', 'btn-offline-options', 'btn-retry',
        'btn-open-app-settings', 'btn-open-library', 'btn-switch-edit',
        'capture-loading', 'capture-error', 'capture-error-text', 'capture-ready',
        'clip-title', 'clip-meta', 'clip-warnings', 'clip-lang-mismatch',
        'excerpt-box', 'clip-excerpt', 'edit-text-field', 'clip-text',
        'mode-chips', 'selection-hint', 'clip-pair-row',
        'clip-pair-base', 'clip-pair-target', 'clip-pair-swap',
      ]) {
        byId.set(id, createMockElement('div', id));
      }
      const modeSel = createMockElement('button');
      modeSel.dataset.mode = 'selection';
      modeSel.setAttribute('aria-disabled', 'true');
      byId.get('mode-chips').querySelectorAll = (s) => (s === '[data-mode]' ? [modeSel] : []);
      doc.documentElement = { dataset: {} };

      const btnSubmit = byId.get('btn-submit');
      btnSubmit.focus = () => { doc.activeElement = btnSubmit; };
      btnSubmit.focus();

      const feedback = createPopupFeedback({ doc });
      feedback.syncSubmitButton({ submitting: false, disabled: true });
      assert.equal(btnSubmit.disabled, false);
      assert.equal(btnSubmit.getAttribute('aria-disabled'), 'true');
      assert.equal(doc.activeElement, btnSubmit);

      // showSubmitFieldError announces via #live-assertive
      feedback.showSubmitFieldError(byId.get('clip-text'), 'Enter text first.');
      await flushLiveRegion();
      assert.equal(assertive.textContent, 'Enter text first.');
      assert.equal(byId.get('clip-text').getAttribute('aria-describedby'), 'submit-error');

      // cycleTheme announces new theme politely; runAsync surfaces failures visibly and assertively
      let openOptionsThrows = false;
      const ctrl = createPopupController({
        doc,
        win: { matchMedia: () => ({ matches: false }), addEventListener() {} },
        chromeApi: {
          storage: { local: { async get() { return {}; }, async set() {} } },
          runtime: {
            async sendMessage() { return { ok: true }; },
            openOptionsPage() {
              if (openOptionsThrows) throw new Error('Options page unavailable');
            },
          },
        },
      });
      ctrl.bind();

      // Clicking aria-disabled selection mode chip does not switch mode
      await modeSel.trigger('click');
      assert.notEqual(ctrl.state.mode, 'selection');

      // Theme change announces politely
      await ctrl.cycleTheme();
      await flushLiveRegion();
      assert.match(polite.textContent, /Theme changed to Sepia/);

      // Rejected runAsync action displays visible error and announces assertively
      assertive.textContent = '';
      openOptionsThrows = true;
      await byId.get('btn-options').trigger('click');
      await flushLiveRegion();
      assert.equal(byId.get('submit-error').hidden, false);
      assert.match(byId.get('submit-error').textContent, /Open options failed: Options page unavailable/);
      assert.match(assertive.textContent, /Open options failed: Options page unavailable/);
    });
  });

  it('static HTML and CSS meet Wave 48G heading, landmark, forced-colors, and hover-guard contracts', () => {
    const popupHtml = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/popup.html'), 'utf8');
    const popupCss = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/popup.css'), 'utf8');
    const optionsHtml = fs.readFileSync(path.join(REPO_ROOT, 'packages/extension/options.html'), 'utf8');
    const componentsCss = fs.readFileSync(path.join(REPO_ROOT, 'packages/ui/static/components.css'), 'utf8');
    const indexHtml = fs.readFileSync(path.join(REPO_ROOT, 'packages/ui/static/index.html'), 'utf8');

    // popup.html: no role=status on #status-pill, aria-disabled on selection chip, ul#jobs-list, h2 + aria-labelledby on all cards
    const statusPillLine = popupHtml.split('\n').find((ln) => ln.includes('id="status-pill"'));
    assert.ok(statusPillLine && !statusPillLine.includes('role="status"'));
    assert.match(popupHtml, /data-mode="selection"[^>]*aria-disabled="true"/);
    assert.doesNotMatch(popupHtml, /data-mode="selection"[^>]*\sdisabled(?=[\s>])/);
    assert.match(popupHtml, /<ul class="jobs-list" id="jobs-list"><\/ul>/);
    for (const headingId of ['offline-title', 'llm-warning-title', 'capture-heading', 'weave-heading', 'jobs-heading']) {
      assert.match(popupHtml, new RegExp(`<section[^>]*aria-labelledby="${headingId}"`));
      assert.match(popupHtml, new RegExp(`<h2[^>]*id="${headingId}"`));
    }

    // options.html: hover guards and server-url-heading h2
    assert.match(optionsHtml, /\.btn:hover:not\(:disabled\):not\(\[aria-disabled="true"\]\)/);
    assert.match(optionsHtml, /\.btn\.primary:hover:not\(:disabled\):not\(\[aria-disabled="true"\]\)/);
    assert.match(optionsHtml, /<section class="card" aria-labelledby="server-url-heading">/);
    assert.match(optionsHtml, /<h2 class="field-label" id="server-url-heading">/);

    // forced-colors parity in components.css and popup.css
    const compFc = componentsCss.slice(componentsCss.indexOf('@media (forced-colors: active)'));
    assert.match(compFc, /\.choice:disabled,\s*\.choice\[aria-disabled="true"\]/s);
    const popupFc = popupCss.slice(popupCss.indexOf('@media (forced-colors: active)'));
    assert.match(popupFc, /\.warn-card/);
    assert.match(popupFc, /\.error-box/);
    assert.match(popupFc, /\.warnings-box/);
    assert.match(popupFc, /\.lang-mismatch-box/);
    assert.match(popupCss, /\.choice:disabled,\s*\.choice\[aria-disabled="true"\]/s);

    // index.html: semantic ul#activity-list
    assert.match(indexHtml, /<ul class="activity-list" id="activity-list"><\/ul>/);
  });
});
