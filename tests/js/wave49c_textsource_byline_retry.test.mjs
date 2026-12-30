import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_BYLINE_CHARS,
  buildLinkImportBody,
} from '../../packages/ui/static/js/lib/import-view-models.js';
import {
  canRetryJob,
  renderJobCardHtml,
} from '../../packages/ui/static/js/lib/job-card.js';
import {
  jobState,
  renderActivity,
} from '../../packages/ui/static/js/components/jobs.js';

async function waitFor(predicate, { timeoutMs = 1000, intervalMs = 5 } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
  assert.ok(predicate(), 'timed out waiting for expected condition');
}

function makeEl(id = '', { hidden = false, dataset = {} } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const children = [];
  const el = {
    id,
    hidden,
    disabled: false,
    textContent: '',
    innerHTML: '',
    dataset: { ...dataset },
    children,
    style: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      for (const fn of [...(listeners.get(type) || [])]) {
        fn({ target: el, preventDefault() {}, stopPropagation() {}, ...event });
      }
    },
    contains(other) { return other === el || children.includes(other); },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {},
  };
  return el;
}

describe('Wave 49C: TextSource byline_hint, job card controls, and retryJobById', () => {
  it('buildLinkImportBody includes trimmed/clamped byline_hint when reusing preflight text', () => {
    const withByline = buildLinkImportBody(
      'https://example.com/essay',
      {
        title: 'Essay Title',
        byline: '  Elena Morales  ',
        source_url: 'https://example.com/essay',
        plain_text: 'Paragraph one.\n\nParagraph two.',
      },
      { titleHint: '', level: 'B1', ratio: 0.3, weave: 'default' },
    );
    assert.deepEqual(withByline, {
      url: null,
      text: 'Paragraph one.\n\nParagraph two.',
      source_url: 'https://example.com/essay',
      title_hint: 'Essay Title',
      byline_hint: 'Elena Morales',
      level: 'B1',
      ratio: 0.3,
      weave: 'default',
    });

    const clamped = buildLinkImportBody(
      'https://example.com/long-byline',
      {
        title: 'Essay Title',
        byline: 'A'.repeat(MAX_BYLINE_CHARS + 50),
        source_url: 'https://example.com/long-byline',
        plain_text: 'Body text.',
      },
      { titleHint: '', level: 'B1', ratio: 0.3, weave: 'default' },
    );
    assert.equal(clamped.byline_hint.length, MAX_BYLINE_CHARS);

    const blankByline = buildLinkImportBody(
      'https://example.com/blank-byline',
      {
        title: 'Essay Title',
        byline: '   ',
        source_url: 'https://example.com/blank-byline',
        plain_text: 'Body text.',
      },
      { titleHint: '', level: 'B1', ratio: 0.3, weave: 'default' },
    );
    assert.equal('byline_hint' in blankByline, false);
  });

  it('renders both Retry and Switch to Paste controls for failed long Link jobs with URL retry_params', () => {
    const failedLongLinkJob = {
      id: 'j-long-fail',
      status: 'failed',
      title: 'Long Web Essay. B1, 25% Spanish',
      error: 'LLM request timed out',
      retryable: true,
      retry_params: {
        url: 'https://example.com/long-essay',
        title_hint: 'Long Web Essay',
        level: 'B1',
        ratio: 0.25,
        weave: 'word',
        language_pair: 'en-es',
      },
    };
    assert.equal(canRetryJob(failedLongLinkJob), true);
    const html = renderJobCardHtml(failedLongLinkJob, { targetLabel: 'Spanish', showRecovery: true });
    assert.match(html, /data-job-retry="j-long-fail"/);
    assert.match(html, /data-job-paste="j-long-fail"/);
  });

  it('retryJobById forwards byline_hint on short Link retries and retries long Link jobs via url', async () => {
    const prevDoc = globalThis.document;
    const prevFetch = globalThis.fetch;

    const panel = makeEl('activity', { hidden: false });
    const list = makeEl('activity-list');
    const toastEl = makeEl('toast', { hidden: true });
    const statusBanner = makeEl('activity-status', { hidden: true });
    const byId = {
      '#activity': panel,
      '#activity-list': list,
      '#activity-status': statusBanner,
      '#toast': toastEl,
    };

    const postedBodies = [];
    const jsonResp = (obj, status = 200) => ({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => 'application/json' },
      text: async () => JSON.stringify(obj),
      json: async () => obj,
    });

    globalThis.document = {
      querySelector: (sel) => byId[sel] || null,
      querySelectorAll: () => [],
      createElement: () => makeEl('div'),
      activeElement: null,
    };
    globalThis.fetch = async (url, opts) => {
      if (String(url) === '/api/import') {
        postedBodies.push(JSON.parse(opts.body));
        const nextId = `j-retry-${postedBodies.length}`;
        return jsonResp({ job_id: nextId });
      }
      if (String(url).startsWith('/api/jobs/')) {
        const id = String(url).split('/').pop();
        return jsonResp({ id, status: 'queued', title: 'Retried' });
      }
      return jsonResp({ ok: true });
    };

    try {
      jobState.clear();
      jobState.set('j-short', {
        id: 'j-short',
        status: 'failed',
        title: 'Short Link',
        created_at: 20,
        retryable: true,
        language_pair: 'en-es',
        retry_params: {
          text: 'Short article body.',
          source_url: 'https://example.com/short',
          title_hint: 'Short Link',
          byline_hint: 'Elena Morales',
          level: 'B1',
          ratio: 0.25,
          weave: 'word',
          language_pair: 'en-es',
        },
      });
      jobState.set('j-long', {
        id: 'j-long',
        status: 'failed',
        title: 'Long Link',
        created_at: 10,
        retryable: true,
        language_pair: 'en-es',
        retry_params: {
          url: 'https://example.com/long',
          title_hint: 'Long Link',
          level: 'B1',
          ratio: 0.25,
          weave: 'word',
          language_pair: 'en-es',
        },
      });

      renderActivity();

      const shortRetryBtn = makeEl('btn-retry-short', { dataset: { jobRetry: 'j-short' } });
      shortRetryBtn.closest = (sel) => (sel === '[data-job-retry]' ? shortRetryBtn : null);
      list.children.push(shortRetryBtn);
      list.dispatch('click', { target: shortRetryBtn });

      await waitFor(() => postedBodies.length === 1 && jobState.has('j-retry-1'));
      assert.deepEqual(postedBodies[0], {
        url: null,
        html: null,
        text: 'Short article body.',
        source_url: 'https://example.com/short',
        title_hint: 'Short Link',
        byline_hint: 'Elena Morales',
        level: 'B1',
        ratio: 0.25,
        weave: 'word',
        language_pair: 'en-es',
      });

      const longRetryBtn = makeEl('btn-retry-long', { dataset: { jobRetry: 'j-long' } });
      longRetryBtn.closest = (sel) => (sel === '[data-job-retry]' ? longRetryBtn : null);
      list.children.push(longRetryBtn);
      list.dispatch('click', { target: longRetryBtn });

      await waitFor(() => postedBodies.length === 2 && jobState.has('j-retry-2'));
      assert.deepEqual(postedBodies[1], {
        url: 'https://example.com/long',
        html: null,
        text: null,
        source_url: null,
        title_hint: 'Long Link',
        level: 'B1',
        ratio: 0.25,
        weave: 'word',
        language_pair: 'en-es',
      });
    } finally {
      jobState.clear();
      globalThis.document = prevDoc;
      globalThis.fetch = prevFetch;
    }
  });
});
