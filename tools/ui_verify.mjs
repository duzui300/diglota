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
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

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

async function waitForHttp(url, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return res;
    } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function openCdp(port) {
  const res = await waitForHttp(`http://127.0.0.1:${port}/json/list`, 15000);
  const targets = await res.json();
  const pageTarget = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
  if (!pageTarget) throw new Error('No CDP page target available');

  const ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });

  let seq = 0;
  const pending = new Map();
  const pageErrors = [];
  const consoleErrors = [];

  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(String(event.data));
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
      return;
    }
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params?.exceptionDetails;
      pageErrors.push(d?.exception?.description || d?.text || 'Runtime exception');
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params?.type === 'error') {
      const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
      consoleErrors.push(text);
    }
  });

  function send(method, params = {}) {
    const id = ++seq;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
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
    await send('Page.navigate', { url });
    await new Promise((r) => setTimeout(r, 200));
  }

  await send('Page.enable');
  await send('Runtime.enable');

  return {
    ws,
    send,
    evalJson,
    waitFor,
    goto,
    pageErrors,
    consoleErrors,
    close() {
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
        `document.getElementById('pair-base')?.value === ${JSON.stringify(baseCode)} && document.getElementById('pair-target')?.value === ${JSON.stringify(targetCode)} && !document.getElementById('pair-base')?.disabled`,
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
        `document.getElementById('pair-base')?.value === ${JSON.stringify(baseCode)} && !document.getElementById('pair-base')?.disabled`,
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
        `document.getElementById('pair-target')?.value === ${JSON.stringify(targetCode)} && !document.getElementById('pair-target')?.disabled`,
        10000,
        `switch target to ${targetCode}`,
      );
    }
  }

  const esCount = await cdp.evalJson(`document.querySelectorAll('.card').length`);
  check('en-es library renders 8 starter lessons', esCount === 8, `got ${esCount}`);

  await selectPair('en', 'fr');
  await cdp.waitFor(`document.querySelectorAll('.card').length === 6`, 10000, 'en-fr library cards');
  const frCount = await cdp.evalJson(`document.querySelectorAll('.card').length`);
  check('en-fr library renders 6 starter lessons', frCount === 6, `got ${frCount}`);

  await selectPair('en', 'ja');
  await cdp.waitFor(`document.querySelectorAll('.card').length === 3`, 10000, 'en-ja library cards');
  const enjaCount = await cdp.evalJson(`document.querySelectorAll('.card').length`);
  check('en-ja library renders 3 starter lessons', enjaCount === 3, `got ${enjaCount}`);

  await selectPair('en', 'ko');
  await cdp.waitFor(`document.querySelectorAll('.card').length === 3`, 10000, 'en-ko library cards');
  const enkoCount = await cdp.evalJson(`document.querySelectorAll('.card').length`);
  check('en-ko library renders 3 starter lessons', enkoCount === 3, `got ${enkoCount}`);

  await selectPair('ja', 'ko');
  await cdp.waitFor(`document.querySelectorAll('.card').length === 5`, 10000, 'ja-ko library cards');
  const jakoCount = await cdp.evalJson(`document.querySelectorAll('.card').length`);
  check('ja-ko library renders 5 starter lessons', jakoCount === 5, `got ${jakoCount}`);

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

  await selectPair('en', 'es');
  await cdp.waitFor(`document.querySelectorAll('.card').length === 8`, 10000, 'return to en-es library');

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
  const fadeActive = await cdp.evalJson(`document.body.classList.contains('dim-english')`);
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
  await cdp.waitFor(`document.getElementById('pop-save')?.disabled === true`, 10000, 'word saved state');
  check('word click popover resolves offline glossary and saves to deck', true);
  await cdp.evalJson(`document.getElementById('pop-close').click()`);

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
  await cdp.waitFor(`document.getElementById('btn-done')?.disabled === true`, 10000, 'article marked finished');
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
  await cdp.evalJson(`document.getElementById('modal-close').click()`);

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

  await cdp.goto(`${baseUrl}/#/stats`);
  await cdp.waitFor(`document.querySelectorAll('.progress-hero .tile').length === 4`, 10000, 'progress hero tiles');
  const progressInfo = await cdp.evalJson(`({
    tiles: document.querySelectorAll('.progress-hero .tile').length,
    finishedText: document.querySelector('.progress-hero .tile .v')?.textContent?.trim(),
    hasHistoryRow: document.querySelectorAll('.history-row').length >= 1,
    hasActivity: Boolean(document.getElementById('activity-chart')),
    hasRemovedMap: /passage map|weekly challenge/i.test(document.getElementById('view').textContent || ''),
  })`);
  check('Progress view shows finished article, 30-day activity, and zero removed sections',
    progressInfo.tiles === 4 && progressInfo.finishedText === '1' && progressInfo.hasHistoryRow && progressInfo.hasActivity && !progressInfo.hasRemovedMap,
    JSON.stringify(progressInfo));

  check('zero uncaught JS exceptions', cdp.pageErrors.length === 0, cdp.pageErrors.join('; '));
  check('zero console errors', cdp.consoleErrors.length === 0, cdp.consoleErrors.join('; '));
}

async function main() {
  let serverProc = null;
  let browserProc = null;
  let cdp = null;
  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'diglota-ui-verify-'));
  const dataDir = path.join(tempRoot, 'data');
  const profileDir = path.join(tempRoot, 'chrome-profile');
  fs.mkdirSync(dataDir, { recursive: true });
  fs.mkdirSync(profileDir, { recursive: true });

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
        stdio: 'ignore',
      });
      await waitForHttp(`${baseUrl}/api/status`, 20000);
    }

    const browserBin = findBrowser();
    const cdpPort = await findFreePort();
    browserProc = spawn(browserBin, [
      '--headless=new',
      `--remote-debugging-port=${cdpPort}`,
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--window-size=1440,900',
      `--user-data-dir=${profileDir}`,
      'about:blank',
    ], { stdio: 'ignore' });

    cdp = await openCdp(cdpPort);
    console.log(`Diglota UI verify (${baseUrl})`);
    await runSuite(cdp, baseUrl);
  } finally {
    if (cdp) cdp.close();
    if (browserProc && !browserProc.killed) {
      try { browserProc.kill(); } catch {}
    }
    if (serverProc && !serverProc.killed) {
      try { serverProc.kill(); } catch {}
    }
    await new Promise((r) => setTimeout(r, 300));
    try { fs.rmSync(tempRoot, { recursive: true, force: true }); } catch {}
  }

  console.log(`\n${passed.length} passed, ${failed.length} failed`);
  if (failed.length) {
    for (const item of failed) console.error(`  - ${item}`);
    process.exit(1);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
