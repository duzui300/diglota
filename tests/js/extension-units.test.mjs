import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import {
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
  TRUNCATION_WARNINGS,
  capSourceUrl,
  capText,
  capTextWithMeta,
  capTitleHint,
} from '../../packages/extension/lib/payload.js';
import { createServiceWorkerController } from '../../packages/extension/service-worker.js';
import { POLL_ALARM, createSwJobsManager } from '../../packages/extension/lib/sw-jobs.js';
import { createMessageRouter } from '../../packages/extension/lib/sw-router.js';
import {
  MENU_PAGE,
  MENU_SELECTION,
  registerContextMenus,
} from '../../packages/extension/lib/sw-context-menu.js';
import { createPopupCaptureController } from '../../packages/extension/lib/popup-capture.js';
import { createPopupPairController } from '../../packages/extension/lib/popup-pair.js';
import { createPopupJobsController } from '../../packages/extension/lib/popup-jobs.js';

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const CAPTURE_JS_PATH = path.join(REPO_ROOT, 'packages/extension/capture.js');

describe('extension/lib/payload.js', () => {
  it('caps title hints, strips whitespace, and returns null for blank input', () => {
    assert.equal(capTitleHint('   '), null);
    assert.equal(capTitleHint(null), null);
    assert.equal(capTitleHint('  Morning Coffee  '), 'Morning Coffee');
    const longTitle = 'A'.repeat(MAX_TITLE_CHARS + 50);
    assert.equal(capTitleHint(longTitle).length, MAX_TITLE_CHARS);
  });

  it('validates and caps source URLs, strips oversized query strings, and rejects invalid/non-http URLs', () => {
    assert.equal(capSourceUrl(''), null);
    assert.equal(capSourceUrl('chrome://settings'), null);
    assert.equal(capSourceUrl('javascript:alert(1)'), null);
    assert.equal(capSourceUrl('ftp://example.com/file'), null);
    assert.equal(capSourceUrl('https://example.com/article?a=1'), 'https://example.com/article?a=1');

    const longQueryUrl = `https://example.com/story?q=${'x'.repeat(MAX_URL_CHARS)}`;
    assert.equal(capSourceUrl(longQueryUrl), 'https://example.com/story');

    const longPathUrl = `https://example.com/${'p'.repeat(MAX_URL_CHARS + 10)}`;
    assert.equal(capSourceUrl(longPathUrl), null);
  });

  it('caps text at MAX_TEXT_CHARS, exposes truncation metadata, and returns null for empty strings', () => {
    assert.equal(capText('   \n\t  '), null);
    assert.equal(capText('  hello world  '), 'hello world');
    assert.deepEqual(capTextWithMeta('   '), { text: null, truncated: false });
    assert.deepEqual(capTextWithMeta('  hello world  '), { text: 'hello world', truncated: false });
    const huge = 'b'.repeat(MAX_TEXT_CHARS + 100);
    assert.equal(capText(huge).length, MAX_TEXT_CHARS);
    const hugeMeta = capTextWithMeta(huge);
    assert.equal(hugeMeta.text.length, MAX_TEXT_CHARS);
    assert.equal(hugeMeta.truncated, true);
    assert.ok(TRUNCATION_WARNINGS.page.length > 0);
    assert.ok(TRUNCATION_WARNINGS.text.length > 0);
  });
});

describe('extension/service-worker.js and sw-* / popup-* modules', () => {
  function createChromeStub() {
    const store = {};
    const alarms = new Map();
    const badge = { text: '', color: '' };
    const menus = [];
    const notifications = [];
    return {
      store,
      alarms,
      badge,
      menus,
      notifications,
      chromeApi: {
        runtime: {
          id: 'ext-unit-test',
          getURL: (p) => `chrome-extension://ext-unit-test/${p || ''}`,
        },
        storage: {
          local: {
            async get(keys) {
              if (Array.isArray(keys)) {
                const out = {};
                for (const k of keys) if (k in store) out[k] = store[k];
                return out;
              }
              return { ...store };
            },
            async set(values) {
              Object.assign(store, values);
            },
          },
        },
        alarms: {
          async create(name, info) { alarms.set(name, info); },
          async clear(name) { alarms.delete(name); },
          async get(name) { return alarms.get(name) || null; },
        },
        action: {
          async setBadgeText({ text }) { badge.text = text; },
          async setBadgeBackgroundColor({ color }) { badge.color = color; },
        },
        contextMenus: {
          removeAll(cb) { menus.length = 0; cb?.(); },
          create(item) { menus.push(item); },
        },
        notifications: {
          async create(id, opts) { notifications.push({ id, opts }); },
        },
        tabs: {
          async create() {},
        },
      },
    };
  }

  it('tracks job queue ordering, alarm sync, badge updates, and polling transitions', async () => {
    const stub = createChromeStub();
    let pollCalls = 0;
    const sw = createServiceWorkerController({
      chromeApi: stub.chromeApi,
      discoverServerImpl: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787', status: { ok: true } }),
      createApiClientImpl: () => async () => {
        pollCalls += 1;
        return {
          id: 'job-1',
          status: pollCalls >= 2 ? 'done' : 'running',
          progress: pollCalls >= 2 ? 1 : 0.5,
          stage: pollCalls >= 2 ? 'done' : 'weaving',
          result: pollCalls >= 2 ? { slug: 'morning-coffee', title: 'Morning Coffee' } : null,
        };
      },
    });

    await sw.jobsManager.trackJob({
      id: 'job-1',
      baseUrl: 'http://127.0.0.1:8787',
      title: 'First',
      status: 'running',
      createdAt: 100,
    }, 'http://127.0.0.1:8787');
    await sw.jobsManager.trackJob({
      id: 'job-2',
      baseUrl: 'http://127.0.0.1:8787',
      title: 'Second',
      status: 'done',
      createdAt: 200,
    }, 'http://127.0.0.1:8787');

    const jobs = await sw.jobsManager.getStoredJobs();
    assert.equal(jobs[0].id, 'job-2', 'newest job should be ordered first');
    assert.equal(jobs[1].id, 'job-1');
    assert.equal(stub.badge.text, '1', 'one active job should set badge text to 1');
    assert.ok(stub.alarms.has(POLL_ALARM), 'active job should schedule poll alarm');

    // First poll: still running
    await sw.jobsManager.pollJobsNow();
    assert.equal(stub.badge.text, '1');

    // Second poll: transitions to done, clears badge and alarm
    await sw.jobsManager.pollJobsNow();
    const after = await sw.jobsManager.getStoredJobs();
    const job1 = after.find((j) => j.id === 'job-1');
    assert.equal(job1.status, 'done');
    assert.equal(stub.badge.text, '✓');
    assert.equal(stub.alarms.has(POLL_ALARM), false);
  });

  it('registers context menus and exercises sw-jobs, sw-router, popup-capture, and popup-jobs exports', async () => {
    const stub = createChromeStub();
    registerContextMenus(stub.chromeApi);
    assert.ok(stub.menus.some((m) => m.id === MENU_PAGE));
    assert.ok(stub.menus.some((m) => m.id === MENU_SELECTION));

    const jobsMgr = createSwJobsManager({
      chromeApi: stub.chromeApi,
      createApiClientImpl: () => async () => ({ status: 'done' }),
      discoverServerImpl: async () => ({ ok: true, baseUrl: 'http://127.0.0.1:8787' }),
    });
    assert.equal(typeof jobsMgr.getStoredJobs, 'function');

    const router = createMessageRouter({
      jobsManager: jobsMgr,
    });
    assert.equal(typeof router.onMessage, 'function');
    assert.equal(typeof router.handleAction, 'function');

    const captureState = {
      baseUrl: 'http://127.0.0.1:8787',
      status: {
        active_pair: 'en-es',
        language: { base: { code: 'en', name: 'English' }, target: { code: 'es', name: 'Spanish' } },
        profiles: [{ code: 'en', name: 'English' }, { code: 'es', name: 'Spanish' }, { code: 'ja', name: 'Japanese' }],
      },
      capture: { url: 'https://example.com/post' },
      mode: 'edit',
      lastAnnouncements: new Map(),
      inspectSeq: 0,
      inspectController: null,
    };
    const metaEl = { textContent: '' };
    const warningsEl = { hidden: true, innerHTML: '' };
    const miniDoc = {
      activeElement: null,
      querySelector: (sel) => (sel === '#clip-meta' ? metaEl : sel === '#clip-warnings' ? warningsEl : null),
      querySelectorAll: () => [],
    };
    let stateChangeCount = 0;
    const popupCapture = createPopupCaptureController({
      state: captureState,
      doc: miniDoc,
      chromeApi: stub.chromeApi,
      announceOnce: () => {},
      moveFocusIfLost: () => false,
      onStateChange: () => { stateChangeCount += 1; },
    });
    assert.equal(typeof popupCapture.captureActiveTab, 'function');
    popupCapture.updateEditModeMeta('日本語の文章を編集するテストです');
    assert.match(metaEl.textContent, /words \(edited\) · example\.com/);
    assert.equal(warningsEl.hidden, true);
    popupCapture.showCaptureReady();
    assert.equal(stateChangeCount, 1);

    let refreshedCount = 0;
    const popupPair = createPopupPairController({
      state: captureState,
      doc: miniDoc,
      announceOnce: () => {},
      moveFocusIfLost: () => false,
      onStatusRefreshed: () => { refreshedCount += 1; },
      onInspectNeeded: () => {},
    });
    assert.equal(typeof popupPair.handlePairChange, 'function');
    assert.deepEqual(popupPair.resolveActiveCodes(captureState.status), { activeBase: 'en', activeTarget: 'es' });
    assert.equal(popupPair.resolveMismatchTargetPair('ja')?.id, 'ja-es');
    assert.equal(refreshedCount, 0);

    const popupJobs = createPopupJobsController({
      state: { baseUrl: 'http://127.0.0.1:8787', jobs: [], lastJobStatuses: new Map() },
      doc: miniDoc,
      sendBg: async () => ({ ok: true }),
      moveFocusIfLost: () => false,
    });
    assert.equal(typeof popupJobs.renderJobs, 'function');
  });
});

describe('extension/capture.js via node:vm', () => {
  function runCaptureInVm({ href = 'https://example.com/post', protocol = 'https:', title = 'Test Article', selection = '', doc = null } = {}) {
    const src = fs.readFileSync(CAPTURE_JS_PATH, 'utf8');
    assert.equal(/^\s*(?:import|export)\b/m.test(src), false, 'capture.js must remain a classic non-module MV3 script');

    const defaultDoc = doc || {
      title,
      head: {
        children: [],
        cloneNode() { return { childNodes: [], children: [], querySelectorAll: () => [], outerHTML: '<head></head>' }; },
      },
      body: {
        innerText: 'This is a sufficiently long article paragraph about coffee roasting and Spanish language learning.',
        textContent: 'This is a sufficiently long article paragraph about coffee roasting and Spanish language learning.',
        cloneNode() {
          return {
            tagName: 'BODY',
            nodeType: 1,
            childNodes: [],
            attributes: [],
            getAttribute: () => null,
            removeAttribute: () => {},
            querySelectorAll: () => [],
            outerHTML: '<body><article><p>This is a sufficiently long article paragraph about coffee roasting and Spanish language learning.</p></article></body>',
          };
        },
      },
      querySelector: () => null,
      querySelectorAll: () => [],
    };

    const sandbox = {
      URL,
      TextEncoder,
      location: { href, protocol },
      document: defaultDoc,
      window: {
        location: { href, protocol },
        getSelection: () => ({
          rangeCount: selection ? 1 : 0,
          toString: () => selection,
          getRangeAt: () => ({ cloneContents: () => ({ textContent: selection }) }),
        }),
      },
    };
    sandbox.globalThis = sandbox;
    sandbox.self = sandbox;
    return vm.runInNewContext(src, sandbox, { filename: 'capture.js' });
  }

  it('rejects unsupported browser internal protocols', () => {
    for (const protocol of ['chrome:', 'edge:', 'about:', 'chrome-extension:', 'moz-extension:', 'devtools:']) {
      const res = runCaptureInVm({ href: `${protocol}//settings`, protocol });
      assert.equal(res.ok, false);
      assert.equal(res.code, 'unsupported_page');
    }
  });

  it('strips sensitive meta tags, selects article container, and caps title/selection/url limits', () => {
    function makeMiniNode(tagName, attrs = {}, children = []) {
      const attrMap = new Map(Object.entries(attrs));
      const node = {
        nodeType: 1,
        tagName: tagName.toUpperCase(),
        childNodes: [...children],
        get attributes() {
          return Array.from(attrMap.entries()).map(([name, value]) => ({ name, value }));
        },
        getAttribute(name) {
          return attrMap.has(name) ? attrMap.get(name) : null;
        },
        setAttribute(name, value) {
          attrMap.set(name, String(value));
        },
        removeAttribute(name) {
          attrMap.delete(name);
        },
        appendChild(child) {
          this.childNodes.push(child);
          return child;
        },
        get textContent() {
          return this.childNodes.map((c) => c.textContent || '').join('');
        },
        get innerText() {
          return this.textContent;
        },
        get outerHTML() {
          const tag = this.tagName.toLowerCase();
          const attrStr = Array.from(attrMap.entries())
            .map(([k, v]) => ` ${k}="${String(v).replace(/"/g, '&quot;')}"`)
            .join('');
          const inner = this.childNodes.map((c) => (c.nodeType === 3 ? c.nodeValue : c.outerHTML)).join('');
          return `<${tag}${attrStr}>${inner}</${tag}>`;
        },
      };
      return node;
    }
    function makeText(text) {
      return { nodeType: 3, nodeValue: text, textContent: text };
    }

    const safeMeta = makeMiniNode('meta', { name: 'description', content: 'ok' });
    const csrfMeta = makeMiniNode('meta', { name: 'csrf-token', content: 'secret-token' });
    const head = makeMiniNode('head', {}, [safeMeta, csrfMeta]);
    const article = makeMiniNode('article', {}, [
      makeMiniNode('p', {}, [makeText('Main article text '.repeat(40))]),
    ]);
    const body = makeMiniNode('body', {}, [article]);
    const htmlEl = makeMiniNode('html', {}, [head, body]);

    const doc = {
      title: 'T'.repeat(500),
      documentElement: htmlEl,
      head,
      body,
      createElement(tag) { return makeMiniNode(tag); },
      createTextNode(text) { return makeText(text); },
      querySelector(sel) { return sel === 'article' ? article : null; },
      querySelectorAll(sel) { return sel === 'article' ? [article] : []; },
    };

    const res = runCaptureInVm({
      href: `https://example.com/news?q=${'z'.repeat(2500)}`,
      protocol: 'https:',
      selection: 'Selected passage '.repeat(4),
      doc,
    });

    assert.equal(res.ok, true);
    assert.equal(res.url, 'https://example.com/news', 'oversized query URL should strip query string');
    assert.equal(res.title.length, 400, 'title should be capped at 400 chars');
    assert.ok(res.selectionText.startsWith('Selected passage'));
    assert.ok(res.html.includes('<article>'));
    assert.equal(res.html.includes('csrf-token'), false, 'sensitive csrf meta tag must be stripped');
    assert.ok(res.html.includes('description'), 'safe description meta tag should remain');
  });
});
