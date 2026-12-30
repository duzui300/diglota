import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import {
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
} from '../../tools/ui_verify.mjs';

describe('tools/ui_verify.mjs Chrome CDP startup and teardown helpers', () => {
  it('buildBrowserArgs uses ephemeral port and applies Linux CI vs Windows flags', () => {
    const linuxCi = buildBrowserArgs('/tmp/profile-ci', 'linux', { CI: 'true' });
    assert.ok(linuxCi.includes('--remote-debugging-port=0'));
    assert.ok(linuxCi.includes('--disable-dev-shm-usage'));
    assert.ok(linuxCi.includes('--no-sandbox'));
    assert.ok(linuxCi.includes('--user-data-dir=/tmp/profile-ci'));
    assert.equal(linuxCi.at(-1), 'about:blank');

    const linuxLocal = buildBrowserArgs('/tmp/profile-local', 'linux', {});
    assert.ok(linuxLocal.includes('--disable-dev-shm-usage'));
    assert.ok(!linuxLocal.includes('--no-sandbox'));

    const winArgs = buildBrowserArgs('C:\\temp\\profile', 'win32', { CI: 'true' });
    assert.ok(winArgs.includes('--remote-debugging-port=0'));
    assert.ok(!winArgs.includes('--disable-dev-shm-usage'));
    assert.ok(!winArgs.includes('--no-sandbox'));
  });

  it('readDevToolsPort reads port from DevToolsActivePort after delayed write', async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ui-verify-port-'));
    try {
      setTimeout(() => {
        fs.writeFileSync(path.join(tmpDir, 'DevToolsActivePort'), '43219\n/devtools/browser/abc\n');
      }, 60);

      const port = await readDevToolsPort(tmpDir, { timeoutMs: 2000, pollIntervalMs: 20 });
      assert.equal(port, 43219);
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it('readDevToolsPort falls back to parsing DevTools listening URL from stderr', async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ui-verify-stderr-'));
    try {
      assert.equal(
        parseDevToolsPortFromStderr('DevTools listening on ws://127.0.0.1:41992/devtools/browser/xyz'),
        41992,
      );
      assert.equal(parseDevToolsPortFromStderr('no devtools url here'), null);

      let stderr = '';
      setTimeout(() => {
        stderr = 'DevTools listening on ws://127.0.0.1:45123/devtools/browser/test-id\n';
      }, 40);

      const port = await readDevToolsPort(tmpDir, {
        timeoutMs: 2000,
        pollIntervalMs: 20,
        getStderr: () => stderr,
      });
      assert.equal(port, 45123);
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it('readDevToolsPort and openCdp abort immediately when isAborted returns a reason', async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ui-verify-abort-'));
    try {
      const startRead = Date.now();
      await assert.rejects(
        () => readDevToolsPort(tmpDir, {
          timeoutMs: 10000,
          isAborted: () => 'Browser process exited early (code=1)',
        }),
        /Browser process exited early \(code=1\)/,
      );
      assert.ok(Date.now() - startRead < 1000, 'readDevToolsPort should abort promptly');

      const startCdp = Date.now();
      await assert.rejects(
        () => openCdp(1, {
          timeoutMs: 10000,
          isAborted: () => 'Browser crashed before CDP',
        }),
        /Browser crashed before CDP/,
      );
      assert.ok(Date.now() - startCdp < 1000, 'openCdp should abort promptly');
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it('createBoundedBuffer truncates output to the trailing maxBytes window', () => {
    const buf = createBoundedBuffer(16);
    assert.equal(buf.text(), '');
    buf.append('0123456789');
    assert.equal(buf.text(), '0123456789');
    buf.append('abcdefghijkl');
    const out = buf.text();
    assert.match(out, /^\[\.\.\.truncated to last 16 bytes\.\.\.\]\n/);
    assert.ok(out.endsWith('6789abcdefghijkl'));
  });

  it('terminateProcessTree escalates to SIGKILL when a detached child ignores SIGTERM', {
    skip: process.platform === 'win32',
  }, async () => {
    const child = spawn(
      process.execPath,
      [
        '-e',
        'process.on("SIGTERM", () => {}); console.log("ready"); setInterval(() => {}, 1000);',
      ],
      {
        detached: true,
        stdio: ['ignore', 'pipe', 'ignore'],
      },
    );

    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Child did not become ready')), 3000);
      child.stdout.once('data', () => {
        clearTimeout(timer);
        resolve();
      });
      child.once('error', (err) => {
        clearTimeout(timer);
        reject(err);
      });
    });

    await terminateProcessTree(child, 150);
    assert.equal(child.signalCode, 'SIGKILL');
    assert.throws(() => process.kill(child.pid, 0), /ESRCH/);
  });
});

describe('tools/ui_verify.mjs CDP network error collector and allowlist helpers', () => {
  it('matchesNetworkAllowlist matches by URL string/RegExp, status, kind, errorText, and predicate', () => {
    const httpEntry = {
      kind: 'http',
      url: 'http://127.0.0.1:8787/api/translate/stream',
      method: 'POST',
      status: 503,
      statusText: 'Service Unavailable',
      errorText: 'Service Unavailable',
      canceled: false,
    };
    const failedEntry = {
      kind: 'failed',
      url: 'http://127.0.0.1:8787/api/jobs/stream',
      method: 'GET',
      status: 0,
      statusText: '',
      errorText: 'net::ERR_CONNECTION_REFUSED',
      canceled: false,
    };

    assert.equal(matchesNetworkAllowlist(httpEntry, []), false);
    assert.equal(matchesNetworkAllowlist(httpEntry, [{ url: '/api/translate/stream', status: 503 }]), true);
    assert.equal(matchesNetworkAllowlist(httpEntry, [{ url: /\/api\/translate\//, status: [401, 503] }]), true);
    assert.equal(matchesNetworkAllowlist(httpEntry, [{ url: '/api/translate/stream', status: 404 }]), false);
    assert.equal(matchesNetworkAllowlist(httpEntry, [{ kind: 'failed', url: '/api/translate/stream' }]), false);
    assert.equal(matchesNetworkAllowlist(failedEntry, [{ kind: 'failed', errorText: /ERR_CONNECTION_REFUSED/ }]), true);
    assert.equal(matchesNetworkAllowlist(httpEntry, [(e) => e.status >= 500 && e.url.includes('/stream')]), true);
  });

  it('createNetworkErrorCollector records HTTP 4xx/5xx and loadingFailed while ignoring 2xx/3xx and navigation cancels', () => {
    const collector = createNetworkErrorCollector();

    collector.onRequestWillBeSent({
      requestId: 'r-ok',
      request: { url: 'http://127.0.0.1:8787/api/status', method: 'GET' },
    });
    assert.equal(
      collector.onResponseReceived({
        requestId: 'r-ok',
        response: { url: 'http://127.0.0.1:8787/api/status', status: 200, statusText: 'OK' },
      }),
      false,
    );
    collector.onLoadingFinished({ requestId: 'r-ok' });

    collector.onRequestWillBeSent({
      requestId: 'r-404',
      request: { url: 'http://127.0.0.1:8787/api/missing', method: 'GET' },
    });
    assert.equal(
      collector.onResponseReceived({
        requestId: 'r-404',
        response: { url: 'http://127.0.0.1:8787/api/missing', status: 404, statusText: 'Not Found' },
      }),
      true,
    );

    collector.onRequestWillBeSent({
      requestId: 'r-500',
      request: { url: 'http://127.0.0.1:8787/api/fail', method: 'POST' },
    });
    assert.equal(
      collector.onResponseReceived({
        requestId: 'r-500',
        response: { url: 'http://127.0.0.1:8787/api/fail', status: 500, statusText: 'Internal Server Error' },
      }),
      true,
    );

    // Benign browser-canceled request during intentional navigation is ignored.
    collector.onRequestWillBeSent({
      requestId: 'r-nav-cancel',
      request: { url: 'http://127.0.0.1:8787/api/library', method: 'GET' },
    });
    assert.equal(
      collector.onLoadingFailed(
        { requestId: 'r-nav-cancel', errorText: 'net::ERR_ABORTED', canceled: true },
        { isNavigating: true },
      ),
      false,
    );

    // Non-navigation canceled or failed request is recorded.
    collector.onRequestWillBeSent({
      requestId: 'r-non-nav-cancel',
      request: { url: 'http://127.0.0.1:8787/api/explain/stream', method: 'POST' },
    });
    assert.equal(
      collector.onLoadingFailed(
        { requestId: 'r-non-nav-cancel', errorText: 'net::ERR_ABORTED', canceled: true },
        { isNavigating: false },
      ),
      true,
    );

    collector.onRequestWillBeSent({
      requestId: 'r-failed',
      request: { url: 'http://127.0.0.1:8787/api/down', method: 'GET' },
    });
    assert.equal(
      collector.onLoadingFailed(
        { requestId: 'r-failed', errorText: 'net::ERR_CONNECTION_REFUSED', canceled: false },
        { isNavigating: true },
      ),
      true,
    );

    assert.equal(collector.errors.length, 4);
    assert.equal(collector.errors[0].status, 404);
    assert.equal(collector.errors[1].status, 500);
    assert.equal(collector.errors[2].canceled, true);
    assert.equal(collector.errors[3].errorText, 'net::ERR_CONNECTION_REFUSED');
    assert.match(formatNetworkError(collector.errors[0]), /^HTTP 404 Not Found GET http:\/\/127\.0\.0\.1:8787\/api\/missing$/);
    assert.match(formatNetworkError(collector.errors[3]), /^FAILED GET http:\/\/127\.0\.0\.1:8787\/api\/down \(net::ERR_CONNECTION_REFUSED\)$/);
  });

  it('withAllowedNetworkErrors scopes expected errors and cleans up even on throw', async () => {
    const collector = createNetworkErrorCollector();

    await collector.withAllowedNetworkErrors({ url: '/api/translate/stream', status: 503 }, async () => {
      assert.equal(
        collector.onResponseReceived({
          response: { url: 'http://127.0.0.1:8787/api/translate/stream', status: 503, statusText: 'Service Unavailable' },
        }),
        false,
      );
      // Unrelated errors inside the block are still recorded.
      assert.equal(
        collector.onResponseReceived({
          response: { url: 'http://127.0.0.1:8787/api/library', status: 500, statusText: 'Server Error' },
        }),
        true,
      );
    });

    // After leaving the scope, the previously allowlisted error is recorded again.
    assert.equal(
      collector.onResponseReceived({
        response: { url: 'http://127.0.0.1:8787/api/translate/stream', status: 503, statusText: 'Service Unavailable' },
      }),
      true,
    );

    await assert.rejects(
      () => collector.withAllowedNetworkErrors({ url: '/api/explain/stream', status: 500 }, async () => {
        throw new Error('boom');
      }),
      /boom/,
    );
    assert.equal(
      collector.onResponseReceived({
        response: { url: 'http://127.0.0.1:8787/api/explain/stream', status: 500, statusText: 'Server Error' },
      }),
      true,
    );

    assert.equal(collector.errors.length, 3);
  });

  it('startMockSseLlmServer streams OpenAI SSE chunks in ok mode and returns 401 in error mode', async () => {
    const mock = await startMockSseLlmServer({ chunkDelayMs: 5 });
    try {
      const okRes = await fetch(`${mock.baseUrl}/chat/completions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages: [{ role: 'user', content: 'Translate this phrase' }], stream: true }),
      });
      assert.equal(okRes.status, 200);
      assert.match(okRes.headers.get('content-type') || '', /text\/event-stream/i);
      const body = await okRes.text();
      assert.ok(body.includes('Mock '));
      assert.ok(body.includes('data: [DONE]'));

      mock.setMode('error');
      assert.equal(mock.getMode(), 'error');
      const errRes = await fetch(`${mock.baseUrl}/chat/completions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages: [{ role: 'user', content: 'Explain grammar' }], stream: true }),
      });
      assert.equal(errRes.status, 401);
      const errJson = await errRes.json();
      assert.match(errJson?.error?.message || '', /mock sse llm failure/);
    } finally {
      await mock.close();
    }
  });
});
