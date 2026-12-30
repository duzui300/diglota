#!/usr/bin/env node
/**
 * Zero-dependency headless Chrome CDP UI verification suite for Diglota.
 *
 * Usage:
 *   node tools/ui_verify.mjs                      # spawns an isolated server + headless browser
 *   node tools/ui_verify.mjs --url http://127.0.0.1:8787
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DEFAULT_CDP_TIMEOUT_MS = 15000;
const DEFAULT_CDP_STARTUP_TIMEOUT_MS = 20000;
const DEFAULT_BROWSER_LAUNCH_ATTEMPTS = 2;
const MAX_BACKEND_STDERR_BYTES = 64 * 1024;

const args = process.argv.slice(2);
const urlFlagIdx = args.indexOf('--url');
const externalUrl = urlFlagIdx >= 0 ? args[urlFlagIdx + 1] : null;

const passed = [];
const failed = [];

function check(name, condition, detail = '') {
  if (condition) {
    passed.push(name);
    console.log(`  PASS  ${name}`);
  } else {
    failed.push(detail ? `${name}: ${detail}` : name);
    console.error(`  FAIL  ${name}${detail ? `  (${detail})` : ''}`);
  }
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      server.close(() => resolve(addr.port));
    });
  });
}

function findBrowser() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('No Chrome or Edge binary found. Set CHROME_PATH to a Chromium executable.');
}

async function waitForHttp(url, timeoutMs = 20000, isAborted = null) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (isAborted) {
      const reason = isAborted();
      if (reason) throw new Error(reason);
    }
    try {
      const res = await fetch(url);
      if (res.ok) return res;
    } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

function createBoundedBuffer(maxBytes = MAX_BACKEND_STDERR_BYTES) {
  let content = '';
  let truncated = false;
  return {
    append(chunk) {
      const text = Buffer.isBuffer(chunk) ? chunk.toString('utf8') : String(chunk ?? '');
      if (!text) return;
      content += text;
      if (Buffer.byteLength(content, 'utf8') > maxBytes) {
        truncated = true;
        const buf = Buffer.from(content, 'utf8');
        content = buf.subarray(buf.length - maxBytes).toString('utf8');
      }
    },
    text() {
      if (!content) return '';
      return truncated ? `[...truncated to last ${maxBytes} bytes...]\n${content}` : content;
    },
  };
}

async function startMockRejectingLlmServer() {
  const server = http.createServer((req, res) => {
    req.resume();
    res.writeHead(401, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: { message: 'mock llm unauthorized' } }));
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      server.removeListener('error', reject);
      resolve();
    });
  });
  const addr = server.address();
  return {
    baseUrl: `http://127.0.0.1:${addr.port}/v1`,
    close() {
      return new Promise((resolve) => server.close(() => resolve()));
    },
  };
}

async function startMockSseLlmServer({ chunkDelayMs = 45 } = {}) {
  let mode = 'ok';
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => {
      const rawBody = Buffer.concat(chunks).toString('utf8');
      if (mode === 'error') {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ error: { message: 'mock sse llm failure' } }));
        return;
      }

      const isExplain = /grammar|explain/i.test(rawBody);
      const deltas = isExplain
        ? ['Mock grammar ', 'explanation ', 'streamed cleanly.']
        : ['Mock ', 'translated ', 'phrase.'];

      res.writeHead(200, {
        'Content-Type': 'text/event-stream; charset=utf-8',
        'Cache-Control': 'no-cache',
        Connection: 'keep-alive',
      });

      let idx = 0;
      const sendNext = () => {
        if (res.writableEnded || res.destroyed) return;
        if (idx < deltas.length) {
          const payload = {
            id: `mock-sse-${idx + 1}`,
            object: 'chat.completion.chunk',
            choices: [{ index: 0, delta: { content: deltas[idx] }, finish_reason: null }],
          };
          res.write(`data: ${JSON.stringify(payload)}\n\n`);
          idx += 1;
          if (chunkDelayMs > 0) {
            const timer = setTimeout(sendNext, chunkDelayMs);
            if (typeof timer.unref === 'function') timer.unref();
          } else {
            sendNext();
          }
          return;
        }
        res.write('data: [DONE]\n\n');
        res.end();
      };
      sendNext();
    });
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      server.removeListener('error', reject);
      resolve();
    });
  });
  const addr = server.address();
  return {
    baseUrl: `http://127.0.0.1:${addr.port}/v1`,
    getMode() {
      return mode;
    },
    setMode(nextMode) {
      mode = nextMode;
    },
    close() {
      return new Promise((resolve) => server.close(() => resolve()));
    },
  };
}

function matchesPattern(value, pattern) {
  if (pattern === undefined || pattern === null) return true;
  if (typeof pattern === 'function') return Boolean(pattern(value));
  if (pattern instanceof RegExp) return pattern.test(String(value ?? ''));
  return String(value ?? '').includes(String(pattern));
}

function matchesStatus(status, expected) {
  if (expected === undefined || expected === null) return true;
  if (typeof expected === 'function') return Boolean(expected(status));
  if (Array.isArray(expected)) return expected.includes(status);
  return status === expected;
}

function matchesNetworkAllowlist(entry, allowlist = []) {
  if (!entry || !Array.isArray(allowlist) || allowlist.length === 0) return false;
  for (const rule of allowlist) {
    if (!rule) continue;
    if (typeof rule === 'function') {
      if (rule(entry)) return true;
      continue;
    }
    if (typeof rule !== 'object') continue;
    if (rule.kind !== undefined && entry.kind !== rule.kind) continue;
    if (!matchesStatus(entry.status, rule.status)) continue;
    if (!matchesPattern(entry.url, rule.url)) continue;
    if (!matchesPattern(entry.errorText, rule.errorText)) continue;
    return true;
  }
  return false;
}

function formatNetworkError(entry) {
  if (!entry) return 'Unknown network error';
  const method = entry.method ? `${entry.method} ` : '';
  const url = entry.url || '<unknown-url>';
  if (entry.kind === 'http') {
    const statusText = entry.statusText ? ` ${entry.statusText}` : '';
    return `HTTP ${entry.status}${statusText} ${method}${url}`;
  }
  const detail = entry.errorText || 'Loading failed';
  return `FAILED ${method}${url} (${detail}${entry.canceled ? ', canceled' : ''})`;
}

function createNetworkErrorCollector() {
  const requests = new Map();
  const errors = [];
  const allowlistStack = [];

  function activeAllowlist() {
    const combined = [];
    for (const scope of allowlistStack) {
      combined.push(...scope);
    }
    return combined;
  }

  function recordIfUnexpected(entry) {
    if (matchesNetworkAllowlist(entry, activeAllowlist())) return false;
    errors.push(entry);
    return true;
  }

  return {
    errors,
    onRequestWillBeSent(params) {
      const requestId = params?.requestId;
      if (!requestId) return;
      requests.set(requestId, {
        url: params?.request?.url || '',
        method: params?.request?.method || 'GET',
      });
    },
    onResponseReceived(params) {
      const response = params?.response;
      const status = Number(response?.status);
      if (!Number.isFinite(status) || status < 400) return false;
      const reqInfo = params?.requestId ? requests.get(params.requestId) : null;
      const entry = {
        kind: 'http',
        url: response?.url || reqInfo?.url || '',
        method: reqInfo?.method || '',
        status,
        statusText: response?.statusText || '',
        errorText: response?.statusText || `HTTP ${status}`,
        canceled: false,
      };
      return recordIfUnexpected(entry);
    },
    onLoadingFailed(params, { isNavigating = false } = {}) {
      const requestId = params?.requestId;
      const reqInfo = requestId ? requests.get(requestId) : null;
      if (requestId) requests.delete(requestId);
      const canceled = Boolean(params?.canceled);
      if (canceled && isNavigating) return false;
      const entry = {
        kind: 'failed',
        url: reqInfo?.url || params?.url || '',
        method: reqInfo?.method || '',
        status: 0,
        statusText: '',
        errorText: params?.errorText || 'Loading failed',
        canceled,
      };
      return recordIfUnexpected(entry);
    },
    onLoadingFinished(params) {
      if (params?.requestId) requests.delete(params.requestId);
    },
    async withAllowedNetworkErrors(rules, fn) {
      const scope = Array.isArray(rules) ? rules : [rules];
      allowlistStack.push(scope);
      try {
        return await fn();
      } finally {
        const idx = allowlistStack.lastIndexOf(scope);
        if (idx >= 0) allowlistStack.splice(idx, 1);
      }
    },
  };
}

async function waitForCdpPageTarget(port, timeoutMs = DEFAULT_CDP_STARTUP_TIMEOUT_MS, isAborted = null) {
  const url = `http://127.0.0.1:${port}/json/list`;
  const deadline = Date.now() + timeoutMs;
  let lastDetail = '';
  while (Date.now() < deadline) {
    if (isAborted) {
      const reason = isAborted();
      if (reason) throw new Error(reason);
    }
    try {
      const res = await fetch(url);
      if (res.ok) {
        const targets = await res.json();
        const pageTarget = Array.isArray(targets)
          ? targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl)
          : null;
        if (pageTarget) return pageTarget;
        lastDetail = ' (CDP endpoint responded without a page target)';
      }
    } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${url}${lastDetail}`);
}

function parseDevToolsPortFromStderr(stderrText) {
  const match = String(stderrText || '').match(
    /DevTools listening on ws:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):(\d+)\//i,
  );
  if (!match) return null;
  const port = Number.parseInt(match[1], 10);
  return Number.isInteger(port) && port > 0 && port <= 65535 ? port : null;
}

async function readDevToolsPort(
  profileDir,
  {
    timeoutMs = DEFAULT_CDP_STARTUP_TIMEOUT_MS,
    isAborted = null,
    getStderr = null,
    pollIntervalMs = 50,
  } = {},
) {
  const activePortPath = path.join(profileDir, 'DevToolsActivePort');
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (isAborted) {
      const reason = isAborted();
      if (reason) throw new Error(reason);
    }
    try {
      const raw = fs.readFileSync(activePortPath, 'utf8');
      const firstLine = raw.split(/\r?\n/, 1)[0]?.trim() || '';
      if (/^\d+$/.test(firstLine)) {
        const port = Number.parseInt(firstLine, 10);
        if (Number.isInteger(port) && port > 0 && port <= 65535) {
          return port;
        }
      }
    } catch {}
    if (typeof getStderr === 'function') {
      const stderrPort = parseDevToolsPortFromStderr(getStderr());
      if (stderrPort) return stderrPort;
    }
    await new Promise((r) => setTimeout(r, pollIntervalMs));
  }
  throw new Error(`Timed out waiting for DevToolsActivePort in ${profileDir}`);
}

function buildBrowserArgs(profileDir, platform = process.platform, env = process.env) {
  const browserArgs = [
    '--headless=new',
    '--remote-debugging-port=0',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--window-size=1440,900',
    `--user-data-dir=${profileDir}`,
  ];
  if (platform === 'linux') {
    browserArgs.push('--disable-dev-shm-usage');
    if (env?.CI) {
      browserArgs.push('--no-sandbox');
    }
  }
  browserArgs.push('about:blank');
  return browserArgs;
}

function killPosixGroupOrProcess(proc, signal) {
  if (!proc?.pid) return;
  try {
    process.kill(-proc.pid, signal);
    return;
  } catch (err) {
    if (err?.code === 'ESRCH') {
      try {
        process.kill(proc.pid, signal);
      } catch (innerErr) {
        if (innerErr?.code !== 'ESRCH') throw innerErr;
      }
      return;
    }
  }
  try {
    proc.kill(signal);
  } catch {}
}

async function terminateProcessTree(proc, timeoutMs = 2000) {
  if (!proc || proc.exitCode !== null || proc.signalCode !== null) return;

  const waitForExit = (waitMs) => new Promise((resolve) => {
    if (proc.exitCode !== null || proc.signalCode !== null) {
      resolve(true);
      return;
    }
    let done = false;
    const finish = (exited) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      proc.removeListener('exit', onExit);
      resolve(exited);
    };
    const onExit = () => finish(true);
    const timer = setTimeout(() => finish(false), waitMs);
    if (typeof timer.unref === 'function') timer.unref();
    proc.once('exit', onExit);
  });

  if (process.platform !== 'win32') {
    try {
      killPosixGroupOrProcess(proc, 'SIGTERM');
    } catch {}
    const exited = await waitForExit(timeoutMs);
    if (!exited && proc.exitCode === null && proc.signalCode === null) {
      try {
        killPosixGroupOrProcess(proc, 'SIGKILL');
      } catch {}
      await waitForExit(500);
    }
    return;
  }

  try {
    proc.kill();
  } catch {}
  const exited = await waitForExit(timeoutMs);
  if (!exited && proc.exitCode === null && proc.signalCode === null && proc.pid) {
    await new Promise((resolve) => {
      try {
        const killer = spawn('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { stdio: 'ignore' });
        killer.once('exit', () => resolve());
        killer.once('error', () => resolve());
      } catch {
        resolve();
      }
    });
    await waitForExit(500);
  }
}

async function openCdp(port, { timeoutMs = DEFAULT_CDP_STARTUP_TIMEOUT_MS, isAborted = null } = {}) {
  const pageTarget = await waitForCdpPageTarget(port, timeoutMs, isAborted);

  const ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });

  let seq = 0;
  const pending = new Map();
  const pageErrors = [];
  const consoleErrors = [];
  const networkCollector = createNetworkErrorCollector();
  let isNavigating = false;
  let wsClosed = false;

  function failAllPending(reason) {
    wsClosed = true;
    for (const [id, entry] of pending) {
      clearTimeout(entry.timer);
      pending.delete(id);
      entry.reject(new Error(`${reason} (pending CDP command: ${entry.method})`));
    }
  }

  ws.addEventListener('close', () => failAllPending('CDP WebSocket closed'));
  ws.addEventListener('error', () => failAllPending('CDP WebSocket error'));

  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(String(event.data));
    if (msg.id && pending.has(msg.id)) {
      const entry = pending.get(msg.id);
      clearTimeout(entry.timer);
      pending.delete(msg.id);
      if (msg.error) entry.reject(new Error(msg.error.message));
      else entry.resolve(msg.result);
      return;
    }
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params?.exceptionDetails;
      pageErrors.push(d?.exception?.description || d?.text || 'Runtime exception');
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params?.type === 'error') {
      const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
      consoleErrors.push(text);
    } else if (msg.method === 'Network.requestWillBeSent') {
      networkCollector.onRequestWillBeSent(msg.params);
    } else if (msg.method === 'Network.responseReceived') {
      networkCollector.onResponseReceived(msg.params);
    } else if (msg.method === 'Network.loadingFailed') {
      networkCollector.onLoadingFailed(msg.params, { isNavigating });
    } else if (msg.method === 'Network.loadingFinished') {
      networkCollector.onLoadingFinished(msg.params);
    }
  });

  function send(method, params = {}, timeoutMs = DEFAULT_CDP_TIMEOUT_MS) {
    if (wsClosed || ws.readyState !== WebSocket.OPEN) {
      return Promise.reject(new Error(`CDP WebSocket is not open for command: ${method}`));
    }
    const id = ++seq;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error(`CDP command timed out after ${timeoutMs}ms: ${method}`));
      }, timeoutMs);
      if (typeof timer.unref === 'function') timer.unref();
      pending.set(id, { resolve, reject, method, timer });
      try {
        ws.send(JSON.stringify({ id, method, params }));
      } catch (err) {
        clearTimeout(timer);
        pending.delete(id);
        reject(err);
      }
    });
  }

  async function evalJson(expression) {
    const res = await send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (res.exceptionDetails) {
      throw new Error(res.exceptionDetails.exception?.description || res.exceptionDetails.text);
    }
    return res.result?.value;
  }

  async function waitFor(predicateExpr, timeoutMs = 10000, label = predicateExpr) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const val = await evalJson(`Boolean(${predicateExpr})`);
      if (val) return;
      await new Promise((r) => setTimeout(r, 100));
    }
    throw new Error(`Timed out waiting for: ${label}`);
  }

  async function goto(url) {
    isNavigating = true;
    try {
      await send('Page.navigate', { url });
      await new Promise((r) => setTimeout(r, 200));
    } finally {
      isNavigating = false;
    }
  }

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Network.enable');

  return {
    ws,
    send,
    evalJson,
    waitFor,
    goto,
    pageErrors,
    consoleErrors,
    networkErrors: networkCollector.errors,
    withAllowedNetworkErrors: networkCollector.withAllowedNetworkErrors,
    close() {
      failAllPending('CDP connection closed');
      try { ws.close(); } catch {}
    },
  };
}

async function runSuite(cdp, baseUrl) {
  await cdp.goto(`${baseUrl}/#/library`);
  await cdp.waitFor(`document.querySelectorAll('.card').length > 0`, 15000, 'initial library cards');

  const navTabs = await cdp.evalJson(
    `Array.from(document.querySelectorAll('.tabs a')).map(a => a.dataset.tab)`
  );
  check('top bar has focused tabs (library, review, stats)', JSON.stringify(navTabs) === JSON.stringify(['library', 'review', 'stats']), JSON.stringify(navTabs));

  const pairControl = await cdp.evalJson(`({
    baseOptions: Array.from(document.querySelectorAll('#pair-base option')).map(o => o.value),
    targetOptions: Array.from(document.querySelectorAll('#pair-target option')).map(o => o.value),
    baseValue: document.getElementById('pair-base')?.value || '',
    targetValue: document.getElementById('pair-target')?.value || '',
    hasSwap: Boolean(document.getElementById('pair-swap')),
  })`);
  check('pair controls expose built-in profiles and swap button',
    pairControl.hasSwap
      && ['en', 'es', 'fr', 'ja', 'ko'].every((c) => pairControl.baseOptions.includes(c) && pairControl.targetOptions.includes(c))
      && pairControl.baseValue === 'en' && pairControl.targetValue === 'es',
    JSON.stringify(pairControl));

  async function selectPair(baseCode, targetCode) {
    const current = await cdp.evalJson(`({
      base: document.getElementById('pair-base')?.value || '',
      target: document.getElementById('pair-target')?.value || '',
    })`);
    if (current.base === baseCode && current.target === targetCode) return;
    if (current.base === targetCode && current.target === baseCode) {
      await cdp.evalJson(`document.getElementById('pair-swap').click()`);
      await cdp.waitFor(
        `document.getElementById('pair-base')?.value === ${JSON.stringify(baseCode)} && document.getElementById('pair-target')?.value === ${JSON.stringify(targetCode)} && !document.getElementById('pair-base')?.disabled && document.getElementById('pair-base')?.getAttribute('aria-disabled') !== 'true'`,
        10000,
        `swap pair to ${baseCode}-${targetCode}`,
      );
      return;
    }
    if (current.base !== baseCode) {
      await cdp.evalJson(`(() => {
        const sel = document.getElementById('pair-base');
        sel.value = ${JSON.stringify(baseCode)};
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      })()`);
      await cdp.waitFor(
        `document.getElementById('pair-base')?.value === ${JSON.stringify(baseCode)} && !document.getElementById('pair-base')?.disabled && document.getElementById('pair-base')?.getAttribute('aria-disabled') !== 'true'`,
        10000,
        `switch base to ${baseCode}`,
      );
    }
    const afterBase = await cdp.evalJson(`document.getElementById('pair-target')?.value || ''`);
    if (afterBase !== targetCode) {
      await cdp.evalJson(`(() => {
        const sel = document.getElementById('pair-target');
        sel.value = ${JSON.stringify(targetCode)};
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      })()`);
      await cdp.waitFor(
        `document.getElementById('pair-target')?.value === ${JSON.stringify(targetCode)} && !document.getElementById('pair-target')?.disabled && document.getElementById('pair-target')?.getAttribute('aria-disabled') !== 'true'`,
        10000,
        `switch target to ${targetCode}`,
      );
    }
  }

  async function verifyPairLibrary(baseCode, targetCode) {
    await selectPair(baseCode, targetCode);
    const apiData = await cdp.evalJson(`fetch('/api/library').then(r => r.json())`);
    const expectedSlugs = Array.isArray(apiData?.articles)
      ? apiData.articles.map((a) => a.slug).filter(Boolean)
      : [];
    const expectedCount = expectedSlugs.length;
    await cdp.waitFor(
      `document.querySelectorAll('.card').length === ${expectedCount}`,
      10000,
      `${baseCode}-${targetCode} library cards (${expectedCount})`,
    );
    const renderedSlugs = await cdp.evalJson(
      `Array.from(document.querySelectorAll('.card')).map(c => c.dataset.slug || '')`,
    );
    const allPresent = expectedSlugs.every((slug) => renderedSlugs.includes(slug));
    check(
      `${baseCode}-${targetCode} library renders all ${expectedCount} lessons from /api/library`,
      expectedCount > 0 && renderedSlugs.length === expectedCount && allPresent,
      `expected=${expectedCount}, rendered=${renderedSlugs.length}`,
    );
    return { expectedCount, expectedSlugs };
  }

  const initialEnEs = await verifyPairLibrary('en', 'es');
  await verifyPairLibrary('en', 'fr');
  await verifyPairLibrary('en', 'ja');
  await verifyPairLibrary('en', 'ko');
  await verifyPairLibrary('ja', 'ko');

  await cdp.evalJson(`document.querySelector('.card .card-open').click()`);
  await cdp.waitFor(`document.querySelectorAll('#prose .es .w').length > 0`, 10000, 'ja-ko reader prose');
  const jakoSample = await cdp.evalJson(`({
    targetWords: document.querySelectorAll('#prose .es .w').length,
    glosses: document.querySelectorAll('#prose .gloss').length,
    hasHangul: /[\\uac00-\\ud7af]/.test(document.querySelector('#prose .es')?.textContent || ''),
    hasKana: /[\\u3040-\\u30ff]/.test(document.querySelector('#prose .en')?.textContent || ''),
  })`);
  check('ja-ko reader renders Korean target spans and Japanese base prose',
    jakoSample.targetWords > 10 && jakoSample.glosses > 5 && jakoSample.hasHangul && jakoSample.hasKana,
    JSON.stringify(jakoSample));

  // Verify RTL Arabic (en-ar) reader rendering: dir="rtl" and Arabic glyphs.
  await verifyPairLibrary('en', 'ar');
  await cdp.evalJson(`document.querySelector('.card .card-open').click()`);
  await cdp.waitFor(`document.querySelectorAll('#prose .es .w').length > 0`, 10000, 'en-ar reader prose');
  await cdp.evalJson(`document.querySelector('#seg-reading-mode [data-reading-mode="target"]')?.click()`);
  await cdp.waitFor(`document.getElementById('prose')?.getAttribute('dir') === 'rtl'`, 5000, 'en-ar #prose dir="rtl" in target mode');
  const enArSample = await cdp.evalJson(`({
    proseDir: document.getElementById('prose')?.getAttribute('dir') || '',
    targetSpanRtlCount: document.querySelectorAll('#prose .es[dir="rtl"]').length,
    targetWords: document.querySelectorAll('#prose .es .w').length,
    hasArabic: /[\\u0600-\\u06ff]/.test(document.getElementById('prose')?.textContent || ''),
  })`);
  await cdp.evalJson(`document.querySelector('#seg-reading-mode [data-reading-mode="bilingual"]')?.click()`);
  check('en-ar reader renders dir="rtl" on #prose and Arabic script characters',
    enArSample.proseDir === 'rtl'
      && enArSample.targetSpanRtlCount > 0
      && enArSample.targetWords > 5
      && enArSample.hasArabic,
    JSON.stringify(enArSample));

  // Verify Chinese Pinyin (en-zh) reader rendering: Hanzi and <ruby>/<rt> Pinyin annotations.
  await verifyPairLibrary('en', 'zh');
  await cdp.evalJson(`document.querySelector('.card .card-open').click()`);
  await cdp.waitFor(
    `document.querySelectorAll('#prose .es .w').length > 0 && document.querySelectorAll('#prose ruby rt').length > 0`,
    10000,
    'en-zh reader prose with ruby Pinyin annotations',
  );
  const enZhSample = await cdp.evalJson(`(() => {
    const rts = Array.from(document.querySelectorAll('#prose ruby rt')).map((el) => (el.textContent || '').trim()).filter(Boolean);
    return {
      targetWords: document.querySelectorAll('#prose .es .w').length,
      rubyCount: document.querySelectorAll('#prose ruby').length,
      rtCount: rts.length,
      hasHanzi: /[\\u4e00-\\u9fff]/.test(document.querySelector('#prose .es')?.textContent || ''),
      hasPinyinRt: rts.some((text) => /[a-zA-Z\\u0100-\\u01ff]/.test(text)),
    };
  })()`);
  check('en-zh reader renders Hanzi and <ruby>/<rt> Pinyin annotations',
    enZhSample.targetWords > 5
      && enZhSample.rubyCount > 0
      && enZhSample.rtCount > 0
      && enZhSample.hasHanzi
      && enZhSample.hasPinyinRt,
    JSON.stringify(enZhSample));

  // Verify Cyrillic (en-ru) reader rendering: Cyrillic characters in target prose.
  await verifyPairLibrary('en', 'ru');
  await cdp.evalJson(`document.querySelector('.card .card-open').click()`);
  await cdp.waitFor(`document.querySelectorAll('#prose .es .w').length > 0`, 10000, 'en-ru reader prose');
  const enRuSample = await cdp.evalJson(`({
    targetWords: document.querySelectorAll('#prose .es .w').length,
    glosses: document.querySelectorAll('#prose .gloss').length,
    hasCyrillic: /[\\u0400-\\u04ff]/.test(document.querySelector('#prose .es')?.textContent || ''),
  })`);
  check('en-ru reader renders Cyrillic target prose and glosses',
    enRuSample.targetWords > 5 && enRuSample.glosses > 0 && enRuSample.hasCyrillic,
    JSON.stringify(enRuSample));

  await selectPair('en', 'es');
  await cdp.waitFor(
    `document.querySelectorAll('.card').length === ${initialEnEs.expectedCount}`,
    10000,
    'return to en-es library',
  );

  // Command palette (#palette): open with Ctrl+K, filter, navigate with ArrowDown/ArrowUp, close with Escape.
  async function dispatchKey(key, code, windowsVirtualKeyCode, modifiers = 0) {
    await cdp.send('Input.dispatchKeyEvent', {
      type: 'keyDown',
      key,
      code,
      modifiers,
      windowsVirtualKeyCode,
      nativeVirtualKeyCode: windowsVirtualKeyCode,
    });
    await cdp.send('Input.dispatchKeyEvent', {
      type: 'keyUp',
      key,
      code,
      modifiers,
      windowsVirtualKeyCode,
      nativeVirtualKeyCode: windowsVirtualKeyCode,
    });
  }

  await dispatchKey('k', 'KeyK', 75, 2);
  await cdp.waitFor(
    `!document.getElementById('palette')?.hidden && document.querySelectorAll('#palette-results .palette-item').length > 0`,
    10000,
    'command palette open',
  );
  const paletteOpenInfo = await cdp.evalJson(`({
    focusedId: document.activeElement?.id || '',
    expanded: document.getElementById('palette-input')?.getAttribute('aria-expanded') || '',
    initialCount: document.querySelectorAll('#palette-results .palette-item').length,
  })`);
  await cdp.evalJson(`(() => {
    const input = document.getElementById('palette-input');
    input.value = 'open';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await cdp.waitFor(`document.querySelectorAll('#palette-results .palette-item').length >= 2`, 5000, 'palette filtered results');
  const activeBefore = await cdp.evalJson(`document.getElementById('palette-input')?.getAttribute('aria-activedescendant') || ''`);
  await dispatchKey('ArrowDown', 'ArrowDown', 40);
  const activeAfterDown = await cdp.evalJson(`document.getElementById('palette-input')?.getAttribute('aria-activedescendant') || ''`);
  await dispatchKey('ArrowUp', 'ArrowUp', 38);
  const activeAfterUp = await cdp.evalJson(`document.getElementById('palette-input')?.getAttribute('aria-activedescendant') || ''`);
  await dispatchKey('Escape', 'Escape', 27);
  await cdp.waitFor(`Boolean(document.getElementById('palette')?.hidden)`, 5000, 'command palette closed');
  check('command palette opens via Ctrl+K, filters, navigates with arrow keys, and closes on Esc',
    paletteOpenInfo.focusedId === 'palette-input'
      && paletteOpenInfo.expanded === 'true'
      && paletteOpenInfo.initialCount > 0
      && activeBefore === 'palette-opt-0'
      && activeAfterDown === 'palette-opt-1'
      && activeAfterUp === 'palette-opt-0',
    JSON.stringify({ paletteOpenInfo, activeBefore, activeAfterDown, activeAfterUp }));

  // Shared lesson preview + offline import + lesson deletion on #/library.
  const firstStarterSlug = initialEnEs.expectedSlugs[0];
  await cdp.evalJson(`(async () => {
    window.__exportedLessonMd = await fetch('/api/transfer/export/' + encodeURIComponent(${JSON.stringify(firstStarterSlug)})).then(r => r.text());
  })()`);
  await cdp.evalJson(`document.getElementById('btn-open-share').click()`);
  await cdp.waitFor(`!document.getElementById('modal').hidden && Boolean(document.getElementById('share-paste'))`, 10000, 'shared lesson modal');
  await cdp.evalJson(`(() => {
    document.getElementById('share-paste').value = window.__exportedLessonMd || '';
    document.getElementById('share-look').click();
  })()`);
  await cdp.waitFor(`Boolean(document.querySelector('#share-report .share-panel')) && Boolean(document.getElementById('share-accept'))`, 10000, 'shared lesson preview');
  const sharePreviewOk = await cdp.evalJson(`({
    hasPanel: Boolean(document.querySelector('#share-report .share-panel')),
    hasFacts: Boolean(document.querySelector('#share-report .share-facts')),
    hasAccept: Boolean(document.getElementById('share-accept')),
  })`);
  check('Shared lesson modal previews exported lesson markdown',
    sharePreviewOk.hasPanel && sharePreviewOk.hasFacts && sharePreviewOk.hasAccept,
    JSON.stringify(sharePreviewOk));

  await cdp.evalJson(`document.getElementById('share-accept').click()`);
  await cdp.waitFor(`document.getElementById('modal').hidden && location.hash.startsWith('#/read/')`, 10000, 'shared lesson imported and opened');
  await cdp.goto(`${baseUrl}/#/library`);
  await cdp.waitFor(
    `document.querySelectorAll('.card').length === ${initialEnEs.expectedCount + 1} && Boolean(document.querySelector('[data-remove-lesson]'))`,
    10000,
    'imported shared lesson listed with Remove button',
  );
  await cdp.evalJson(`document.querySelector('[data-remove-lesson]').click()`);
  const removeArmed = await cdp.evalJson(`document.querySelector('[data-remove-lesson]')?.dataset?.armed === '1'`);
  await cdp.evalJson(`document.querySelector('[data-remove-lesson]').click()`);
  await cdp.waitFor(
    `document.querySelectorAll('.card').length === ${initialEnEs.expectedCount} && !document.querySelector('[data-remove-lesson]')`,
    10000,
    'imported lesson deleted',
  );
  check('Library Remove button arms and deletes an imported lesson', removeArmed);

  await cdp.evalJson(`document.querySelector('.card .card-open').click()`);
  await cdp.waitFor(`document.querySelectorAll('#prose .es .w').length > 0`, 10000, 'en-es reader prose');

  const readerCheck = await cdp.evalJson(`({
    readerBarVisible: !document.getElementById('reader-bar').hidden,
    targetWords: document.querySelectorAll('#prose .es .w').length,
    glosses: document.querySelectorAll('#prose .gloss').length,
    selButtons: Array.from(document.querySelectorAll('#selection-bar button')).map(b => b.dataset.sel),
    hasQuizUi: Boolean(document.querySelector('#quiz-stage, #drills-stage, [data-tab="writing"], [data-tab="quotes"]')),
  })`);
  check('distraction-free reader displays prose, glosses, and clean toolbar',
    readerCheck.readerBarVisible && readerCheck.targetWords > 10 && readerCheck.glosses > 0 && !readerCheck.hasQuizUi,
    JSON.stringify(readerCheck));
  check('selection bar has Hear, Translate, Explain without removed Keep button',
    JSON.stringify(readerCheck.selButtons) === JSON.stringify(['speak', 'translate', 'explain']),
    JSON.stringify(readerCheck.selButtons));

  await cdp.evalJson(`document.querySelector('#seg-reading-mode [data-reading-mode="fade"]').click()`);
  const fadeActive = await cdp.evalJson(`document.body.classList.contains('reading-mode-fade')`);
  check('Fade base reading mode activates cleanly', fadeActive);
  await cdp.evalJson(`document.querySelector('#seg-reading-mode [data-reading-mode="bilingual"]').click()`);

  await cdp.evalJson(`(() => {
    const boldWords = Array.from(document.querySelectorAll('#prose .es.bold .w'));
    const pool = boldWords.length ? boldWords : Array.from(document.querySelectorAll('#prose .es .w'));
    const pick = pool.find((el) => (el.dataset.word || '').length >= 4) || pool[0];
    pick.click();
  })()`);
  await cdp.waitFor(`!document.getElementById('popover').hidden && Boolean(document.getElementById('pop-save'))`, 10000, 'word popover save button');
  const popoverSemantics = await cdp.evalJson(`(() => {
    const pop = document.getElementById('popover');
    return {
      role: pop?.getAttribute('role') || '',
      labelledBy: pop?.getAttribute('aria-labelledby') || '',
      tabindex: pop?.getAttribute('tabindex') || '',
      modal: pop?.getAttribute('aria-modal') || '',
    };
  })()`);
  check('word popover exposes non-modal dialog semantics labeled by #pop-term',
    popoverSemantics.role === 'dialog'
      && popoverSemantics.labelledBy === 'pop-term'
      && popoverSemantics.tabindex === '-1'
      && popoverSemantics.modal !== 'true',
    JSON.stringify(popoverSemantics));
  await cdp.evalJson(`document.getElementById('pop-save').click()`);
  await cdp.waitFor(`document.getElementById('pop-save')?.getAttribute('aria-disabled') === 'true' && !document.getElementById('pop-save')?.disabled && document.getElementById('pop-save')?.textContent?.trim() === 'Saved'`, 10000, 'word saved state');
  check('word click popover resolves offline glossary and saves to deck', true);
  const savedCardRuns = await cdp.evalJson(`(async () => {
    const res = await fetch('/api/review', { headers: { 'X-Diglota-Request': '1' } });
    const data = await res.json();
    const card = (data.cards || [])[0] || null;
    return { count: (data.cards || []).length, contextRuns: card ? card.context_runs : null };
  })()`);
  check('word click popover save persists structured context_runs on review card',
    savedCardRuns.count >= 1
      && Array.isArray(savedCardRuns.contextRuns)
      && savedCardRuns.contextRuns.length > 0
      && savedCardRuns.contextRuns.some((r) => r.role === 'target' && r.text),
    JSON.stringify(savedCardRuns));
  await cdp.evalJson(`document.getElementById('pop-close').click()`);

  // Verify #selection-bar SSE streaming (/api/translate/stream and /api/explain/stream) and error fallback.
  async function selectProseTargetWord(index = 0) {
    const selectedText = await cdp.evalJson(`(() => {
      const words = Array.from(document.querySelectorAll('#prose .es .w'))
        .filter((el) => (el.dataset.word || '').trim().length >= 3);
      const target = words[${index}] || words[0];
      if (!target) return '';
      target.scrollIntoView({ block: 'center' });
      const range = document.createRange();
      range.selectNodeContents(target);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));
      document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
      return sel.toString().trim();
    })()`);
    await cdp.waitFor(`!document.getElementById('selection-bar')?.hidden`, 5000, 'selection bar visible');
    return selectedText;
  }

  const mockSseLlm = await startMockSseLlmServer();
  try {
    await cdp.evalJson(`fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
      body: JSON.stringify({ llm_base_url: ${JSON.stringify(mockSseLlm.baseUrl)}, llm_model: 'mock-sse-model', llm_api_key: 'mock-key' }),
    }).then(r => r.json())`);

    const transWord = await selectProseTargetWord(0);
    await cdp.evalJson(`(() => {
      window.__seenPopTransOut = false;
      window.__seenPopTransText = '';
      const body = document.getElementById('pop-body');
      const capture = () => {
        const el = document.getElementById('pop-trans-out');
        if (el && (el.textContent || '').trim()) {
          window.__seenPopTransOut = true;
          window.__seenPopTransText = el.textContent.trim();
        }
      };
      window.__sseObserver?.disconnect();
      window.__sseObserver = new MutationObserver(capture);
      window.__sseObserver.observe(body, { childList: true, subtree: true, characterData: true });
      document.querySelector('#selection-bar button[data-sel="translate"]').click();
    })()`);
    await cdp.waitFor(
      `!document.getElementById('popover')?.hidden && document.getElementById('pop-body')?.getAttribute('aria-busy') === 'false' && (document.getElementById('pop-body')?.textContent || '').includes('Mock translated phrase.')`,
      10000,
      'selection-bar translate SSE completed',
    );
    const transStreamResult = await cdp.evalJson(`(() => {
      window.__sseObserver?.disconnect();
      return {
        selected: ${JSON.stringify(transWord)},
        seenStreamEl: Boolean(window.__seenPopTransOut),
        streamedText: window.__seenPopTransText || '',
        finalText: (document.getElementById('pop-body')?.textContent || '').trim(),
      };
    })()`);
    check('selection bar Translate streams via /api/translate/stream into #pop-trans-out and #popover',
      Boolean(transStreamResult.selected)
        && transStreamResult.seenStreamEl
        && transStreamResult.finalText.includes('Mock translated phrase.'),
      JSON.stringify(transStreamResult));
    await cdp.evalJson(`document.getElementById('pop-close').click()`);
    await cdp.waitFor(`Boolean(document.getElementById('popover')?.hidden)`, 5000, 'popover closed after translate');

    const explainWord = await selectProseTargetWord(1);
    await cdp.evalJson(`(() => {
      window.__seenPopStreamOut = false;
      window.__seenPopStreamText = '';
      const body = document.getElementById('pop-body');
      const capture = () => {
        const el = document.getElementById('pop-stream-out');
        if (el && (el.textContent || '').trim()) {
          window.__seenPopStreamOut = true;
          window.__seenPopStreamText = el.textContent.trim();
        }
      };
      window.__sseObserver?.disconnect();
      window.__sseObserver = new MutationObserver(capture);
      window.__sseObserver.observe(body, { childList: true, subtree: true, characterData: true });
      document.querySelector('#selection-bar button[data-sel="explain"]').click();
    })()`);
    await cdp.waitFor(
      `!document.getElementById('popover')?.hidden && document.getElementById('pop-body')?.getAttribute('aria-busy') === 'false' && (document.getElementById('pop-body')?.textContent || '').includes('Mock grammar explanation streamed cleanly.')`,
      10000,
      'selection-bar explain SSE completed',
    );
    const explainStreamResult = await cdp.evalJson(`(() => {
      window.__sseObserver?.disconnect();
      return {
        selected: ${JSON.stringify(explainWord)},
        seenStreamEl: Boolean(window.__seenPopStreamOut),
        streamedText: window.__seenPopStreamText || '',
        finalText: (document.getElementById('pop-body')?.textContent || '').trim(),
      };
    })()`);
    check('selection bar Explain streams via /api/explain/stream into #pop-stream-out and #popover',
      Boolean(explainStreamResult.selected)
        && explainStreamResult.seenStreamEl
        && explainStreamResult.finalText.includes('Mock grammar explanation streamed cleanly.'),
      JSON.stringify(explainStreamResult));
    await cdp.evalJson(`document.getElementById('pop-close').click()`);
    await cdp.waitFor(`Boolean(document.getElementById('popover')?.hidden)`, 5000, 'popover closed after explain');

    // Error mode: verify fallback error text renders in #popover when mock SSE LLM fails.
    mockSseLlm.setMode('error');
    await cdp.withAllowedNetworkErrors([{ url: '/api/translate/stream', status: [401, 500, 502, 503] }], async () => {
      await selectProseTargetWord(2);
      await cdp.evalJson(`document.querySelector('#selection-bar button[data-sel="translate"]').click()`);
      await cdp.waitFor(
        `!document.getElementById('popover')?.hidden && document.getElementById('pop-body')?.getAttribute('aria-busy') === 'false' && Boolean(document.querySelector('#pop-body .muted.small'))`,
        10000,
        'selection-bar error fallback rendered in #popover',
      );
    });
    const sseErrorText = await cdp.evalJson(`(document.querySelector('#pop-body .muted.small')?.textContent || '').trim()`);
    check('selection bar renders error fallback text in #popover when SSE mock fails',
      sseErrorText.length > 0 && /mock sse llm failure|401|failed|error|unauthorized/i.test(sseErrorText),
      `errorText=${JSON.stringify(sseErrorText)}`);
    await cdp.evalJson(`(() => {
      window.getSelection()?.removeAllRanges();
      document.getElementById('pop-close')?.click();
    })()`);
    await cdp.waitFor(`Boolean(document.getElementById('popover')?.hidden)`, 5000, 'popover closed after SSE error');
  } finally {
    await cdp.evalJson(`fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
      body: JSON.stringify({ llm_base_url: '', llm_model: '', llm_api_key: '' }),
    }).catch(() => null)`);
    await mockSseLlm.close();
  }

  const tocFocus = await cdp.evalJson(`(() => {
    const link = document.querySelector('#toc .toc-link');
    if (!link) return { skipped: true };
    const expectedId = 'sec-' + link.dataset.goto;
    link.click();
    return {
      skipped: false,
      expectedId,
      activeId: document.activeElement?.id || '',
      tabindex: document.getElementById(expectedId)?.getAttribute('tabindex') || '',
    };
  })()`);
  if (!tocFocus.skipped) {
    check('Reader TOC jump focuses target section heading',
      tocFocus.activeId === tocFocus.expectedId && tocFocus.tabindex === '-1',
      JSON.stringify(tocFocus));
  }

  await cdp.evalJson(`document.getElementById('btn-done').click()`);
  await cdp.waitFor(`document.getElementById('btn-done')?.getAttribute('aria-disabled') === 'true' && !document.getElementById('btn-done')?.disabled && document.getElementById('btn-done')?.textContent?.trim() === 'Finished'`, 10000, 'article marked finished');
  check('Mark as finished records completion', true);

  await cdp.evalJson(`document.getElementById('btn-import').click()`);
  await cdp.waitFor(`!document.getElementById('modal').hidden && Boolean(document.getElementById('import-modes'))`, 10000, 'weave modal');
  const weaveModes = await cdp.evalJson(`Array.from(document.querySelectorAll('#import-modes [data-way]')).map(b => b.dataset.way)`);
  check('+ Weave modal offers link, file, and paste modes',
    JSON.stringify(weaveModes) === JSON.stringify(['link', 'file', 'paste']),
    JSON.stringify(weaveModes));
  await cdp.evalJson(`document.querySelector('#import-modes [data-way="file"]').click()`);
  const hasDropzone = await cdp.evalJson(`!document.getElementById('import-file-fields').hidden && Boolean(document.getElementById('import-dropzone'))`);
  check('+ Weave file mode renders .epub/.txt/.md dropzone', hasDropzone);

  // Submit a pasted import against a fast local mock LLM server, then inspect and clear #activity.
  const mockLlm = await startMockRejectingLlmServer();
  try {
    await cdp.evalJson(`fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
      body: JSON.stringify({ llm_base_url: ${JSON.stringify(mockLlm.baseUrl)}, llm_model: 'mock-model', llm_api_key: 'mock-key' }),
    }).then(r => r.json())`);

    await cdp.evalJson(`document.querySelector('#import-modes [data-way="paste"]').click()`);
    await cdp.waitFor(`!document.getElementById('import-paste-fields').hidden && Boolean(document.getElementById('import-text'))`, 5000, 'paste import fields');
    const samplePaste = [
      'A quiet morning walk through the botanical garden reveals how seasonal light transforms familiar paths into something unexpectedly vivid and memorable for every visitor who slows down to observe the leaves and listen to the wind moving through the canopy.',
      'Along the stone terrace, gardeners prune rosemary, thyme, and lavender while explaining how drought-tolerant plants store moisture through long summer afternoons without losing their fragrance or resilience across changing climates and rocky hillside soils.',
      'Near the glass conservatory, students sketch botanical specimens in linen notebooks and compare detailed notes about how coastal winds, soil drainage, seasonal rainfall, and careful watering shape the growth of young trees from early spring through late autumn.',
      'By midday, the shaded benches fill with readers, cyclists, and neighborhood families who treat the garden as an outdoor library where quiet curiosity, patient observation, and unhurried conversation remain part of everyday city life.',
      'Before leaving through the iron gate, visitors often pause beside the pond to watch carp glide beneath water lilies and notice how even a brief hour outdoors restores clarity and calm to a busy afternoon.',
    ].join('\n\n');
    await cdp.evalJson(`(() => {
      document.getElementById('import-title').value = 'Botanical Walk Smoke Test';
      document.getElementById('import-text').value = ${JSON.stringify(samplePaste)};
      document.getElementById('import-paste-preview-btn').click();
    })()`);
    await cdp.waitFor(`Boolean(document.querySelector('#import-paste-preflight [data-preflight-ok="1"]'))`, 10000, 'paste preflight preview');
    await cdp.evalJson(`document.getElementById('import-go').click()`);
    await cdp.waitFor(`Boolean(document.querySelector('#import-job [data-job-detail] [data-job-id]'))`, 10000, 'pasted import job card');
    await cdp.waitFor(
      `Boolean(document.querySelector('#import-job [data-job-dismiss], #import-job [data-job-retry]'))`,
      10000,
      'pasted import job settled',
    );
    check('+ Weave paste mode previews, submits, and streams background job status', true);
    await cdp.evalJson(`document.getElementById('modal-close').click()`);
    await cdp.waitFor(`document.getElementById('modal').hidden`, 5000, 'weave modal closed');

    await cdp.waitFor(`!document.getElementById('btn-activity').hidden`, 10000, 'activity button visible');
    await cdp.evalJson(`document.getElementById('btn-activity').click()`);
    await cdp.waitFor(`!document.getElementById('activity').hidden`, 5000, 'activity drawer opened');
    const activityState = await cdp.evalJson(`(() => {
      const panel = document.getElementById('activity');
      const scrim = document.getElementById('activity-scrim');
      return {
        role: panel?.getAttribute('role') || '',
        modal: panel?.getAttribute('aria-modal') || '',
        labelledBy: panel?.getAttribute('aria-labelledby') || '',
        scrimVisible: Boolean(scrim && !scrim.hidden),
        jobCards: document.querySelectorAll('#activity-list [data-job-id]').length,
      };
    })()`);
    check('Activity drawer opens as accessible modal dialog and lists background jobs',
      activityState.role === 'dialog'
        && activityState.modal === 'true'
        && activityState.labelledBy === 'activity-title'
        && activityState.scrimVisible
        && activityState.jobCards >= 1,
      JSON.stringify(activityState));

    await cdp.evalJson(`document.getElementById('activity-clear').click()`);
    await cdp.waitFor(
      `document.querySelectorAll('#activity-list [data-job-id]').length === 0 && Boolean(document.querySelector('#activity-list [data-activity-empty="1"]'))`,
      10000,
      'activity drawer cleared',
    );
    await cdp.evalJson(`document.getElementById('activity-close').click()`);
    await cdp.waitFor(`document.getElementById('activity').hidden`, 5000, 'activity drawer closed');
    check('Activity drawer Clear removes finished jobs and restores empty state', true);
  } finally {
    await cdp.evalJson(`fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Diglota-Request': '1' },
      body: JSON.stringify({ llm_base_url: '', llm_model: '', llm_api_key: '' }),
    }).catch(() => null)`);
    await mockLlm.close();
  }

  await cdp.evalJson(`document.getElementById('btn-settings').click()`);
  await cdp.waitFor(`!document.getElementById('modal').hidden && Boolean(document.getElementById('set-base-url'))`, 10000, 'settings modal');
  const settingsUi = await cdp.evalJson(`({
    hasDefault: Boolean(document.getElementById('set-base-url') && document.getElementById('set-model') && document.getElementById('settings-test')),
    hasLookup: Boolean(document.getElementById('set-lookup-base-url') && document.getElementById('set-lookup-model') && document.getElementById('settings-lookup-test')),
    hasTts: Boolean(document.getElementById('settings-tts-presets') && document.getElementById('set-tts-target-voice') && document.getElementById('settings-tts-test') && document.getElementById('settings-tts-cache-clear')),
    hasPlayerVoice: Boolean(document.getElementById('player-voice')),
    hasRemovedJev: /typesafe|jev/i.test(document.getElementById('modal-body').textContent || ''),
    hasRemovedWarm: /warm_glosses|pre-warm/i.test(document.getElementById('modal-body').textContent || ''),
  })`);
  check('Settings modal exposes Default AI + Local Word Lookup + Voice & Audio TTS without removed Jev/warm controls',
    settingsUi.hasDefault && settingsUi.hasLookup && settingsUi.hasTts && settingsUi.hasPlayerVoice && !settingsUi.hasRemovedJev && !settingsUi.hasRemovedWarm,
    JSON.stringify(settingsUi));

  await cdp.evalJson(`document.querySelector('#settings-lookup-presets [data-lookup-preset="ollama"]').click()`);
  await cdp.evalJson(`document.getElementById('settings-save').click()`);
  await cdp.waitFor(`document.getElementById('modal').hidden`, 10000, 'settings modal close after save');
  const savedSettings = await cdp.evalJson(`fetch('/api/settings').then(r => r.json())`);
  check('Settings saves Local Word Lookup endpoint',
    savedSettings.lookup_llm?.override === true && savedSettings.lookup_llm?.base_url === 'http://localhost:11434/v1',
    JSON.stringify(savedSettings.lookup_llm));

  await cdp.evalJson(`document.getElementById('btn-settings').click()`);
  await cdp.waitFor(`!document.getElementById('modal').hidden && Boolean(document.getElementById('set-lookup-clear'))`, 10000, 'reopen settings');
  await cdp.evalJson(`document.getElementById('set-lookup-clear').click()`);
  await cdp.waitFor(`document.getElementById('set-lookup-base-url')?.value === ''`, 10000, 'lookup cleared');
  await cdp.evalJson(`document.getElementById('modal-close').click()`);

  await cdp.goto(`${baseUrl}/#/review`);
  await cdp.waitFor(`document.querySelectorAll('.sub-tabs a').length === 2`, 10000, 'review sub-tabs');
  const subTabs = await cdp.evalJson(`Array.from(document.querySelectorAll('.sub-tabs a')).map(a => a.getAttribute('href'))`);
  check('Review view unifies Review and Saved words sub-tabs',
    JSON.stringify(subTabs) === JSON.stringify(['#/review', '#/cards']),
    JSON.stringify(subTabs));

  await cdp.waitFor(`Boolean(document.getElementById('review-reveal'))`, 10000, 'review reveal button');

  // Switch to Produce mode and verify persistent meaning hint, neutral placeholder, and Produce shortcut footer.
  await cdp.evalJson(`document.querySelector('[data-mode="produce"]').click()`);
  await cdp.waitFor(`Boolean(document.getElementById('cloze-answer'))`, 10000, 'produce input');
  const produceUi = await cdp.evalJson(`({
    hasMeaningHint: Boolean(document.getElementById('produce-meaning-hint')),
    meaningOutsidePrompt: Boolean(document.getElementById('produce-meaning-hint') && !document.getElementById('produce-prompt')?.contains(document.getElementById('produce-meaning-hint'))),
    placeholder: document.getElementById('cloze-answer')?.getAttribute('placeholder') || '',
    shortcutText: document.querySelector('.shortcut-line')?.textContent || '',
    hearText: document.getElementById('card-hear')?.textContent || '',
  })`);
  check('Produce review renders persistent meaning hint and Produce-specific shortcuts',
    produceUi.hasMeaningHint
      && produceUi.meaningOutsidePrompt
      && /Type in /i.test(produceUi.placeholder)
      && /Enter\s*check/i.test(produceUi.shortcutText)
      && /Alt\+S\s*hear/i.test(produceUi.shortcutText)
      && /Alt\+S/i.test(produceUi.hearText),
    JSON.stringify(produceUi));

  // Verify reveal blurs #cloze-answer so keyboard grading works immediately.
  await cdp.evalJson(`(() => {
    const input = document.getElementById('cloze-answer');
    input.focus();
    input.value = 'wrong-guess';
    document.getElementById('cloze-check').click();
  })()`);
  await cdp.waitFor(`document.querySelectorAll('#card-grades button').length === 4`, 10000, 'produce grade buttons');
  const blurredAfterCheck = await cdp.evalJson(`document.activeElement?.id !== 'cloze-answer'`);
  check('Produce checkCloze blurs #cloze-answer so keyboard shortcuts are unlocked', blurredAfterCheck);

  // Navigate away and back directly to #/review while Produce mode is stored; focus must stay on #cloze-answer.
  await cdp.goto(`${baseUrl}/#/library`);
  await cdp.waitFor(`document.querySelectorAll('.card').length > 0`, 10000, 'library before produce route check');
  await cdp.goto(`${baseUrl}/#/review`);
  await cdp.waitFor(`Boolean(document.getElementById('cloze-answer'))`, 10000, 'produce input on direct route');
  const produceDirectFocus = await cdp.evalJson(`document.activeElement?.id || ''`);
  check('Direct navigation to Produce mode keeps focus on #cloze-answer',
    produceDirectFocus === 'cloze-answer',
    `activeElement=${produceDirectFocus}`);

  // Pressing Space on focused mode button activates it (switches to Recognise) instead of being swallowed.
  async function pressSpace() {
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: ' ', code: 'Space', text: ' ', windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: ' ', code: 'Space', windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
  }
  await cdp.evalJson(`document.querySelector('[data-mode="recognise"]').focus()`);
  await pressSpace();
  await cdp.waitFor(`Boolean(document.getElementById('review-reveal')) && !document.getElementById('cloze-answer')`, 10000, 'recognise mode activated via Space');
  check('Space on focused Recognise mode button activates it', true);

  // Pressing Space on non-interactive card surface reveals an unrevealed Recognise card.
  await cdp.evalJson(`document.activeElement?.blur?.()`);
  await pressSpace();
  await cdp.waitFor(`document.querySelectorAll('#card-grades button').length === 4`, 10000, 'recognise card revealed via global Space');
  check('Space on non-interactive surface reveals unrevealed Recognise card', true);

  // Pressing Space on focused Good grade button activates it (does not get swallowed).
  await cdp.evalJson(`document.querySelector('#card-grades button[data-rating="good"]').focus()`);
  await pressSpace();
  await cdp.waitFor(`!document.getElementById('review-undo').hidden`, 10000, 'undo button after Space-graded review');
  check('Space on focused grade button activates it and enables Undo', true);

  // Clicking #review-undo reverts the last rating and restores the card.
  await cdp.evalJson(`document.getElementById('review-undo').click()`);
  await cdp.waitFor(
    `document.getElementById('review-undo').hidden && Boolean(document.getElementById('review-reveal'))`,
    10000,
    'review undo restored card',
  );
  check('Clicking #review-undo reverts rating and restores review card', true);

  // Pressing Space on a focused topbar button (e.g., #btn-settings) on #/review activates it.
  await cdp.evalJson(`document.getElementById('btn-settings').focus()`);
  await pressSpace();
  await cdp.waitFor(`!document.getElementById('modal').hidden && Boolean(document.getElementById('set-base-url'))`, 10000, 'settings modal opened via Space on #/review');
  check('Space on focused header button activates it on #/review', true);
  await cdp.evalJson(`document.getElementById('modal-close').click()`);
  await cdp.waitFor(`document.getElementById('modal').hidden`, 10000, 'settings modal closed');

  await cdp.goto(`${baseUrl}/#/cards`);
  await cdp.waitFor(`document.querySelectorAll('.deck-row').length >= 1`, 10000, 'saved words rows');
  const cardsInfo = await cdp.evalJson(`({
    rows: document.querySelectorAll('.deck-row').length,
    hasExport: Boolean(document.querySelector('a[href="/api/export.csv"]')),
    hasEditBtn: Boolean(document.querySelector('[data-edit-card]')),
  })`);
  check('Saved words tab lists deck rows, Edit action, and Anki CSV export',
    cardsInfo.rows >= 1 && cardsInfo.hasExport && cardsInfo.hasEditBtn,
    JSON.stringify(cardsInfo));

  // Verify inline edit saves gloss + note via PATCH /api/word/{id} without reloading #view.
  await cdp.evalJson(`document.querySelector('[data-edit-card]').click()`);
  await cdp.waitFor(`Boolean(document.querySelector('[data-edit-form]'))`, 10000, 'inline edit form');
  await cdp.evalJson(`(() => {
    const form = document.querySelector('[data-edit-form]');
    form.querySelector('input[name="gloss"]').value = 'edited gloss';
    form.querySelector('input[name="note"]').value = 'custom grammar note';
    form.requestSubmit();
  })()`);
  await cdp.waitFor(`!document.querySelector('[data-edit-form]') && document.querySelector('.deck-note')?.textContent?.includes('custom grammar note')`, 10000, 'inline edit saved');
  check('Saved words inline edit persists gloss and displays note in place', true);

  // Verify #cards-search keeps DOM identity and focus while searching.
  await cdp.evalJson(`(() => {
    const input = document.getElementById('cards-search');
    window.__cardsSearchEl = input;
    input.focus();
    input.value = 'custom grammar';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await new Promise((r) => setTimeout(r, 450));
  const searchStable = await cdp.evalJson(`({
    sameNode: document.getElementById('cards-search') === window.__cardsSearchEl,
    stillFocused: document.activeElement === window.__cardsSearchEl,
    rows: document.querySelectorAll('.deck-row').length,
  })`);
  check('Saved words search preserves input focus and matches note via SQL',
    searchStable.sameNode && searchStable.stillFocused && searchStable.rows >= 1,
    JSON.stringify(searchStable));

  // Verify Wave 12C mobile Saved Words reflow (zero horizontal overflow at 375x812).
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: 375, height: 812, deviceScaleFactor: 2, mobile: true,
  });
  await new Promise((r) => setTimeout(r, 150));
  const mobileCardsMetrics = await cdp.evalJson(`({
    innerWidth: window.innerWidth,
    docScrollWidth: document.documentElement.scrollWidth,
    bodyScrollWidth: document.body.scrollWidth,
    rowCount: document.querySelectorAll('.deck-row').length,
  })`);
  check('Saved words has zero horizontal overflow on 375x812 mobile viewport',
    mobileCardsMetrics.rowCount >= 1
      && mobileCardsMetrics.docScrollWidth <= mobileCardsMetrics.innerWidth
      && mobileCardsMetrics.bodyScrollWidth <= mobileCardsMetrics.innerWidth,
    JSON.stringify(mobileCardsMetrics));
  await cdp.send('Emulation.clearDeviceMetricsOverride');

  // Verify deleting a saved card via two-click arm + confirm.
  await cdp.evalJson(`document.querySelector('[data-drop-card]').click()`);
  const cardDropArmed = await cdp.evalJson(`document.querySelector('[data-drop-card]')?.dataset?.armed === '1'`);
  await cdp.evalJson(`document.querySelector('[data-drop-card]').click()`);
  await cdp.waitFor(`document.querySelectorAll('.deck-row').length === 0`, 10000, 'saved card deleted');
  check('Saved words remove button arms and deletes a card', cardDropArmed);

  await cdp.goto(`${baseUrl}/#/stats`);
  await cdp.waitFor(`document.querySelectorAll('.progress-hero .tile').length === 4`, 10000, 'progress hero tiles');
  const progressInfo = await cdp.evalJson(`({
    tiles: document.querySelectorAll('.progress-hero .tile').length,
    finishedText: document.querySelector('.progress-hero .tile .v')?.textContent?.trim(),
    hasHistoryRow: document.querySelectorAll('.history-row').length >= 1,
    hasActivity: Boolean(document.getElementById('activity-chart')),
    hasRemovedMap: /passage map|weekly challenge/i.test(document.getElementById('view').textContent || ''),
    summaryHeight: document.querySelector('.chart-data-details summary')?.getBoundingClientRect()?.height || 0,
  })`);
  check('Progress view shows finished article, 30-day activity, and zero removed sections',
    progressInfo.tiles === 4 && progressInfo.finishedText === '1' && progressInfo.hasHistoryRow && progressInfo.hasActivity && !progressInfo.hasRemovedMap,
    JSON.stringify(progressInfo));
  check('30-day activity details summary meets 24px minimum target height',
    progressInfo.summaryHeight >= 24,
    `height=${progressInfo.summaryHeight}`);

  // Verify #import-ratio meets 24px minimum target height in Import modal.
  await cdp.evalJson(`document.getElementById('btn-import')?.click()`);
  await cdp.waitFor(`!document.getElementById('modal')?.hidden && Boolean(document.getElementById('import-ratio'))`, 10000, 'import modal range input');
  const importRatioHeight = await cdp.evalJson(`document.getElementById('import-ratio')?.getBoundingClientRect()?.height || 0`);
  check('Import ratio slider meets 24px minimum target height',
    importRatioHeight >= 24,
    `height=${importRatioHeight}`);
  await cdp.evalJson(`document.getElementById('modal-close')?.click()`);
  await cdp.waitFor(`Boolean(document.getElementById('modal')?.hidden)`, 5000, 'import modal closed');

  // Verify mobile Read Aloud start keeps article heading below sticky #reader-bar.
  await cdp.goto(`${baseUrl}/#/read/${encodeURIComponent(firstStarterSlug)}`);
  await cdp.waitFor(`document.querySelectorAll('#prose .sent').length > 0`, 10000, 'reader for mobile read aloud');
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: 375, height: 812, deviceScaleFactor: 2, mobile: true,
  });
  await cdp.evalJson(`window.scrollTo(0, 0)`);
  await new Promise((r) => setTimeout(r, 150));
  await cdp.evalJson(`document.getElementById('btn-read-aloud')?.click()`);
  await new Promise((r) => setTimeout(r, 350));
  const readAloudMobile = await cdp.evalJson(`(() => {
    const bar = document.getElementById('reader-bar')?.getBoundingClientRect();
    const h1 = document.querySelector('.article-head h1')?.getBoundingClientRect();
    return { barBottom: bar ? bar.bottom : 0, h1Top: h1 ? h1.top : 0 };
  })()`);
  await cdp.evalJson(`document.getElementById('player-stop')?.click()`);
  await cdp.send('Emulation.clearDeviceMetricsOverride');
  check('Mobile Read Aloud start keeps article heading below sticky reader bar',
    readAloudMobile.h1Top >= readAloudMobile.barBottom - 2,
    JSON.stringify(readAloudMobile));

  // Verify J2 keyboard journey: Voices popover Escape -> #player-voices-btn -> 2nd Escape closes #read-player and restores focus to #btn-read-aloud.
  await cdp.evalJson(`document.getElementById('btn-read-aloud')?.click()`);
  await cdp.waitFor(`!document.getElementById('read-player')?.hidden`, 5000, 'read-player open for keyboard journey');
  await cdp.evalJson(`document.getElementById('player-voices-btn')?.click()`);
  await cdp.waitFor(`!document.getElementById('player-voices-popover')?.hidden`, 5000, 'voices popover open');
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await cdp.waitFor(`Boolean(document.getElementById('player-voices-popover')?.hidden)`, 5000, 'voices popover closed on 1st Escape');
  const afterFirstEscId = await cdp.evalJson(`document.activeElement?.id || ''`);
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await cdp.waitFor(`Boolean(document.getElementById('read-player')?.hidden)`, 5000, 'read-player closed on 2nd Escape');
  const afterSecondEscId = await cdp.evalJson(`document.activeElement?.id || ''`);
  check('Read-aloud Escape stack restores focus to #player-voices-btn then #btn-read-aloud',
    afterFirstEscId === 'player-voices-btn' && afterSecondEscId === 'btn-read-aloud',
    `afterFirstEsc=${afterFirstEscId}, afterSecondEsc=${afterSecondEscId}`);

  // Verify activating #player-stop while focused restores focus to #btn-read-aloud.
  await cdp.evalJson(`document.getElementById('btn-read-aloud')?.click()`);
  await cdp.waitFor(`!document.getElementById('read-player')?.hidden`, 5000, 'read-player reopened');
  await cdp.evalJson(`(() => { const stop = document.getElementById('player-stop'); stop?.focus(); stop?.click(); })()`);
  await cdp.waitFor(`Boolean(document.getElementById('read-player')?.hidden)`, 5000, 'read-player closed on stop');
  const afterStopId = await cdp.evalJson(`document.activeElement?.id || ''`);
  check('Activating focused #player-stop restores focus to #btn-read-aloud',
    afterStopId === 'btn-read-aloud',
    `activeElement=${afterStopId}`);

  check('zero uncaught JS exceptions', cdp.pageErrors.length === 0, cdp.pageErrors.join('; '));
  check('zero console errors', cdp.consoleErrors.length === 0, cdp.consoleErrors.join('; '));
  check(
    'zero unexpected network errors',
    cdp.networkErrors.length === 0,
    cdp.networkErrors.map(formatNetworkError).join('; '),
  );
}

async function launchBrowserWithCdp(browserBin, tempRoot, maxAttempts = DEFAULT_BROWSER_LAUNCH_ATTEMPTS) {
  let lastError = null;
  let lastBrowserStderr = '';

  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const profileDir = path.join(tempRoot, `chrome-profile-${attempt}`);
    fs.mkdirSync(profileDir, { recursive: true });

    const browserStderr = createBoundedBuffer();
    let browserExitedEarly = null;
    const browserProc = spawn(browserBin, buildBrowserArgs(profileDir), {
      stdio: ['ignore', 'ignore', 'pipe'],
      detached: process.platform !== 'win32',
    });
    browserProc.stderr?.on('data', (chunk) => browserStderr.append(chunk));
    browserProc.once('error', (err) => {
      browserExitedEarly = `Browser process failed to start: ${err.message}`;
    });
    browserProc.once('exit', (code, signal) => {
      browserExitedEarly = `Browser process exited before CDP was ready (code=${code}, signal=${signal})`;
    });

    try {
      const cdpPort = await readDevToolsPort(profileDir, {
        timeoutMs: DEFAULT_CDP_STARTUP_TIMEOUT_MS,
        isAborted: () => browserExitedEarly,
        getStderr: () => browserStderr.text(),
      });
      const cdp = await openCdp(cdpPort, {
        timeoutMs: DEFAULT_CDP_STARTUP_TIMEOUT_MS,
        isAborted: () => browserExitedEarly,
      });
      return { browserProc, cdp, browserStderr };
    } catch (err) {
      lastError = err;
      lastBrowserStderr = browserStderr.text().trim();
      await terminateProcessTree(browserProc);
      if (attempt < maxAttempts) {
        console.warn(
          `CDP browser launch attempt ${attempt}/${maxAttempts} failed (${err.message}); retrying...`
        );
        await new Promise((r) => setTimeout(r, 500));
      }
    }
  }

  if (lastBrowserStderr) {
    console.error('\n--- Captured browser stderr ---\n' + lastBrowserStderr + '\n--- End browser stderr ---');
  }
  throw lastError;
}

async function main() {
  let serverProc = null;
  let browserProc = null;
  let browserStderr = null;
  let cdp = null;
  const backendStderr = createBoundedBuffer();
  let serverExitedEarly = null;
  let runError = null;
  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'diglota-ui-verify-'));
  const dataDir = path.join(tempRoot, 'data');
  fs.mkdirSync(dataDir, { recursive: true });

  try {
    let baseUrl = externalUrl;
    if (!baseUrl) {
      const port = await findFreePort();
      baseUrl = `http://127.0.0.1:${port}`;
      const pythonBin = process.platform === 'win32' ? 'python' : 'python3';
      serverProc = spawn(pythonBin, ['run.py', '--port', String(port)], {
        cwd: ROOT,
        env: {
          ...process.env,
          DIGLOT_DATA: dataDir,
          DIGLOT_CORPUS: path.join(ROOT, 'corpus'),
          DIGLOT_PAIR: 'en-es',
          LLM_BASE_URL: '',
          LLM_API_KEY: '',
          LLM_MODEL: '',
          LOOKUP_LLM_BASE_URL: '',
          LOOKUP_LLM_API_KEY: '',
          LOOKUP_LLM_MODEL: '',
          WEAVE_LLM_BASE_URL: '',
          WEAVE_LLM_API_KEY: '',
          WEAVE_LLM_MODEL: '',
        },
        stdio: ['ignore', 'ignore', 'pipe'],
      });
      serverProc.stderr?.on('data', (chunk) => backendStderr.append(chunk));
      serverProc.once('exit', (code, signal) => {
        serverExitedEarly = `Backend server exited unexpectedly (code=${code}, signal=${signal})`;
      });
      await waitForHttp(`${baseUrl}/api/status`, 20000, () => serverExitedEarly);
    }

    const browserBin = findBrowser();
    ({ browserProc, cdp, browserStderr } = await launchBrowserWithCdp(browserBin, tempRoot));
    console.log(`Diglota UI verify (${baseUrl})`);
    await runSuite(cdp, baseUrl);
  } catch (err) {
    runError = err;
  } finally {
    if (cdp) cdp.close();
    await terminateProcessTree(browserProc);
    await terminateProcessTree(serverProc);
    try { fs.rmSync(tempRoot, { recursive: true, force: true }); } catch {}
  }

  const capturedStderr = backendStderr.text().trim();
  const capturedBrowserStderr = browserStderr?.text().trim() || '';
  if (runError) {
    if (capturedBrowserStderr) {
      console.error('\n--- Captured browser stderr ---\n' + capturedBrowserStderr + '\n--- End browser stderr ---');
    }
    if (capturedStderr) {
      console.error('\n--- Captured backend stderr ---\n' + capturedStderr + '\n--- End backend stderr ---');
    }
    throw runError;
  }

  console.log(`\n${passed.length} passed, ${failed.length} failed`);
  if (failed.length) {
    for (const item of failed) console.error(`  - ${item}`);
    if (capturedBrowserStderr) {
      console.error('\n--- Captured browser stderr ---\n' + capturedBrowserStderr + '\n--- End browser stderr ---');
    }
    if (capturedStderr) {
      console.error('\n--- Captured backend stderr ---\n' + capturedStderr + '\n--- End backend stderr ---');
    }
    process.exit(1);
  }
}

export {
  buildBrowserArgs,
  createBoundedBuffer,
  createNetworkErrorCollector,
  formatNetworkError,
  matchesNetworkAllowlist,
  openCdp,
  parseDevToolsPortFromStderr,
  readDevToolsPort,
  startMockSseLlmServer,
  terminateProcessTree,
};

const isDirectRun = Boolean(
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url),
);

if (isDirectRun) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
