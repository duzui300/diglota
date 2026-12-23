import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import {
  buildBrowserArgs,
  createBoundedBuffer,
  openCdp,
  parseDevToolsPortFromStderr,
  readDevToolsPort,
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
