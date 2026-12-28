import { $, $$, announce, clearFieldError, escapeHtml, setFieldError, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { onSwitchToPaste } from '../lib/events.js';
import { statusInfo, store, switchLanguagePair } from '../lib/state.js';
import {
  baseCode,
  baseName,
  findPairById,
  getAllSupportedPairs,
  getAvailablePairs,
  getAvailableProfiles,
  getLanguagePair,
  pairLabel,
  targetCode,
  targetName,
} from '../lib/language.js';
import { openModal } from '../components/overlays.js';
import { updateJob } from '../components/jobs.js';
import {
  importChoice,
  importControlsHtml,
  invalidateImportOptions,
  loadImportOptions,
  wireImportControls,
} from '../components/import-controls.js';
import { openSettings } from './settings-modal.js';
import {
  createFileImportController,
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
  MIN_SOURCE_WORDS,
} from './import-file.js';
import {
  createPreflightRunner,
  primaryLangSubtag,
  renderPreflightResult,
} from './import-preflight.js';

export { findPairById, primaryLangSubtag };

let importMode = store.get('importMode', 'link');
let switchToPasteBound = false;
let activeResetSubmitButton = null;

function bindSwitchToPasteEvent() {
  if (switchToPasteBound) return;
  switchToPasteBound = true;
  onSwitchToPaste((event) => {
    const detail = event?.detail || {};
    const url = detail.url || '';
    const title = detail.title || '';
    const modal = $('#modal');
    const form = $('#import-form');
    if (modal && !modal.hidden && form && $('#import-text')) {
      applyImportMode('paste');
      const srcInput = $('#import-source-url');
      if (srcInput && url) srcInput.value = url;
      const titleInput = $('#import-title');
      if (titleInput && title && !titleInput.value.trim()) titleInput.value = title;
      $('#import-text')?.focus();
      activeResetSubmitButton?.();
      return;
    }
    openImport('', title, { mode: 'paste', sourceUrl: url });
  });
}

bindSwitchToPasteEvent();

function linkFieldsHtml(prefill, visible) {
  return `<div class="field" id="import-link-fields" ${visible ? '' : 'hidden'}>
    <label for="import-url">Article URL</label>
    <div class="import-url-row">
      <input type="url" id="import-url" maxlength="${MAX_URL_CHARS}" placeholder="https://…" value="${escapeHtml(prefill)}">
      <button type="button" class="btn sm" id="import-preview-btn">Preview</button>
    </div>
    <p class="field-error" id="import-url-error" role="alert" hidden></p>
    <div id="import-link-preflight"></div>
  </div>`;
}

function fileFieldsHtml(visible) {
  return `<div class="field" id="import-file-fields" ${visible ? '' : 'hidden'}>
    <label for="import-file-input">Local file <span class="muted">(.epub, .txt, .md)</span></label>
    <div class="dropzone" id="import-dropzone" tabindex="0" role="button" aria-label="Drop or choose an .epub, .txt, or .md file">
      <input type="file" id="import-file-input" accept=".epub,.txt,.md,.markdown,application/epub+zip,text/plain,text/markdown" hidden>
      <div class="dropzone-title">Drop or choose a file (<code>.epub</code>, <code>.txt</code>, <code>.md</code>)</div>
      <div class="small muted" id="import-file-status" role="status" aria-live="polite" aria-atomic="true">Pick a book chapter, plain text, or a ready-made lesson file.</div>
    </div>
    <p class="field-error" id="import-file-error" role="alert" hidden></p>
    <div id="import-diglot-callout" hidden></div>
    <div class="field" id="import-chapter-field" hidden style="margin-top:12px">
      <label for="import-chapter">Chapter</label>
      <select id="import-chapter" aria-describedby="import-chapter-preview"></select>
    </div>
    <p class="small muted" id="import-chapter-preview" role="status" aria-live="polite" aria-atomic="true" style="margin:6px 0 0" hidden></p>
  </div>`;
}

function pasteFieldsHtml(visible) {
  return `<div class="field" id="import-paste-fields" ${visible ? '' : 'hidden'}>
    <div class="row" style="justify-content:space-between;margin-bottom:4px">
      <label for="import-text" style="margin:0">Article text</label>
      <button type="button" class="btn ghost sm" id="import-paste-preview-btn">Preview text</button>
    </div>
    <textarea id="import-text" rows="9" dir="auto"
              placeholder="Copy an article from your browser and paste it here, headline and all."></textarea>
    <p class="field-error" id="import-text-error" role="alert" hidden></p>
    <p class="small muted" style="margin:6px 0 0">Keep blank lines between paragraphs so each paragraph weaves cleanly.</p>
    <div id="import-paste-preflight"></div>
  </div>`;
}

function collectImportProfiles(activePair) {
  const profileMap = new Map();
  const addProfile = (prof) => {
    if (prof?.code && !profileMap.has(prof.code)) {
      profileMap.set(prof.code, prof);
    }
  };
  for (const prof of getAvailableProfiles()) addProfile(prof);
  for (const pair of getAvailablePairs()) {
    addProfile(pair?.base);
    addProfile(pair?.target);
  }
  for (const pair of getAllSupportedPairs()) {
    addProfile(pair?.base);
    addProfile(pair?.target);
  }
  addProfile(activePair?.base);
  addProfile(activePair?.target);
  return [...profileMap.values()];
}

function profileOptionsHtml(profiles, selectedCode) {
  return profiles
    .map((p) => `<option value="${escapeHtml(p.code)}" ${p.code === selectedCode ? 'selected' : ''}>${escapeHtml(p.name)}</option>`)
    .join('');
}

function importSourceHtml(prefill, titleHint, sourceUrl = '') {
  const link = importMode === 'link';
  const file = importMode === 'file';
  const paste = importMode === 'paste';
  const active = getLanguagePair();
  const activeBase = active?.base?.code || baseCode();
  const activeTarget = active?.target?.code || targetCode();
  const profiles = collectImportProfiles(active);
  const baseOptions = profileOptionsHtml(profiles, activeBase);
  const targetOptions = profileOptionsHtml(profiles, activeTarget);

  return `
    <div class="import-pair-bar">
      <span class="import-pair-label" id="import-pair-label">Active language pair</span>
      <div class="pair-control" id="import-pair-control" role="group" aria-labelledby="import-pair-label">
        <select id="import-pair-base" class="pair-select" aria-label="Base language" title="Base language" data-current="${escapeHtml(activeBase)}">${baseOptions}</select>
        <button type="button" id="import-pair-swap" class="pair-swap" aria-label="Swap base and target languages" title="Swap base and target languages">⇄</button>
        <select id="import-pair-target" class="pair-select" aria-label="Target language" title="Target language" data-current="${escapeHtml(activeTarget)}">${targetOptions}</select>
      </div>
    </div>
    <p class="small muted" style="margin-top:0" id="import-lede"></p>
    <div class="chips" id="import-modes" role="group" aria-label="Import source">
      <button type="button" class="choice sm ${link ? 'active' : ''}" data-way="link" aria-pressed="${link ? 'true' : 'false'}">From a link</button>
      <button type="button" class="choice sm ${file ? 'active' : ''}" data-way="file" aria-pressed="${file ? 'true' : 'false'}">From a file</button>
      <button type="button" class="choice sm ${paste ? 'active' : ''}" data-way="paste" aria-pressed="${paste ? 'true' : 'false'}">Paste the text</button>
    </div>
    ${linkFieldsHtml(prefill, link)}
    ${fileFieldsHtml(file)}
    ${pasteFieldsHtml(paste)}
    <div class="field">
      <label for="import-title">Title <span class="muted" id="import-title-note"></span></label>
      <input type="text" id="import-title" dir="auto" maxlength="${MAX_TITLE_CHARS}" value="${escapeHtml(titleHint)}">
      <p class="field-error" id="import-title-error" role="alert" hidden></p>
    </div>
    <div class="field" id="import-source-field" ${paste ? '' : 'hidden'}>
      <label for="import-source-url">Original URL (optional)</label>
      <input type="url" id="import-source-url" maxlength="${MAX_URL_CHARS}" placeholder="https://…, kept with the lesson for reference" value="${escapeHtml(sourceUrl)}">
      <p class="field-error" id="import-source-url-error" role="alert" hidden></p>
    </div>`;
}

function modeLedeText(mode, baseLabel, langLabel) {
  if (mode === 'link') {
    return `Fetch a ${baseLabel} web article and weave it into ${langLabel} with vocabulary and grammar notes. Runs in the background so you can keep reading.`;
  }
  if (mode === 'file') {
    return `Drop a local .epub book, .txt, or .md file. Pick a chapter to weave into ${langLabel}, or import a pre-woven .md lesson offline in one click.`;
  }
  return `Paste any ${baseLabel} article text to weave into ${langLabel} without fetching a URL. Works great for paywalled or reader-view articles.`;
}

function applyImportMode(mode, { focusInput = true } = {}) {
  const valid = mode === 'link' || mode === 'file' || mode === 'paste' ? mode : 'link';
  importMode = valid;
  store.set('importMode', valid);
  syncToggleGroup($$('[data-way]'), (b) => b.dataset.way === valid);
  clearFieldError($('#import-url'), $('#import-url-error'));
  clearFieldError($('#import-dropzone'), $('#import-file-error'));
  clearFieldError($('#import-chapter'), $('#import-file-error'));
  clearFieldError($('#import-text'), $('#import-text-error'));
  clearFieldError($('#import-title'), $('#import-title-error'));
  clearFieldError($('#import-source-url'), $('#import-source-url-error'));
  const link = valid === 'link';
  const file = valid === 'file';
  const paste = valid === 'paste';
  $('#import-link-fields').hidden = !link;
  $('#import-file-fields').hidden = !file;
  $('#import-paste-fields').hidden = !paste;
  $('#import-source-field').hidden = !paste;
  const lede = $('#import-lede');
  if (lede) lede.textContent = modeLedeText(valid, baseName(), targetName());
  const note = $('#import-title-note');
  if (note) {
    note.textContent = link
      ? '(optional, overrides the fetched headline)'
      : file
        ? '(filled from the file or selected chapter)'
        : '(optional, if the headline is not the first line)';
  }
  if (focusInput) {
    const focus = link ? $('#import-url') : (paste ? $('#import-text') : null);
    if (focus && !focus.value) focus.focus();
  }
}

function createPairSwitcher(
  preflightState,
  resetSubmitButton,
  { getFileCtrl = () => null, getRunPreflight = () => null } = {},
) {
  const baseSelect = $('#import-pair-base');
  const targetSelect = $('#import-pair-target');
  const swapBtn = $('#import-pair-swap');
  const controls = [baseSelect, targetSelect, swapBtn].filter(Boolean);
  let inFlightPairValues = null;

  const syncSelectsToActive = () => {
    const curBase = baseCode();
    const curTarget = targetCode();
    if (baseSelect) {
      baseSelect.value = curBase;
      if (baseSelect.dataset) baseSelect.dataset.current = curBase;
    }
    if (targetSelect) {
      targetSelect.value = curTarget;
      if (targetSelect.dataset) targetSelect.dataset.current = curTarget;
    }
  };

  const switchImportPair = async (nextPairId, { source = 'base' } = {}) => {
    if (!nextPairId || controls.some((el) => isAriaDisabled(el))) return;
    const fromPreflight = source === 'preflight';
    const [parsedBase, parsedTarget] = String(nextPairId).split('-');
    if (baseSelect && parsedBase) baseSelect.value = parsedBase;
    if (targetSelect && parsedTarget) targetSelect.value = parsedTarget;
    inFlightPairValues = {
      base: baseSelect?.value ?? parsedBase ?? null,
      target: targetSelect?.value ?? parsedTarget ?? null,
    };
    controls.forEach((el) => setAriaDisabled(el, true, { busy: true }));
    try {
      await switchLanguagePair(nextPairId);
      syncSelectsToActive();
      invalidateImportOptions();
      const nextOptions = await loadImportOptions();
      const controlsHost = $('#import-controls-host');
      if (controlsHost) {
        controlsHost.innerHTML = importControlsHtml(nextOptions);
        wireImportControls();
      }
      applyImportMode(importMode, { focusInput: false });
      resetSubmitButton();
      getFileCtrl()?.refreshPairState?.();
      if (preflightState.lastData) {
        const lastMode = preflightState.lastData.mode;
        const shouldReinspect = lastMode === 'link'
          || (lastMode === 'paste' && Boolean($('#import-source-url')?.value.trim()));
        const runPreflight = getRunPreflight();
        if (shouldReinspect && typeof runPreflight === 'function') {
          await runPreflight(lastMode);
        } else {
          renderPreflightResult(lastMode, preflightState.lastData.inspected, {
            silent: true,
            onSwitchPair: (pairId) => switchImportPair(pairId, { source: 'preflight' }),
          });
        }
      }
      announce(`Active language pair switched to ${pairLabel(getLanguagePair())}`);
    } catch (err) {
      syncSelectsToActive();
      toast(err.message, 'err');
    } finally {
      inFlightPairValues = null;
      controls.forEach((el) => setAriaDisabled(el, false, { busy: false }));
      if (fromPreflight) {
        const target = baseSelect || targetSelect || $('#import-go');
        if (target && !target.disabled && typeof target.focus === 'function') {
          target.focus();
        }
      }
    }
  };

  if (baseSelect && targetSelect) {
    baseSelect.addEventListener('change', () => {
      if (isAriaDisabled(baseSelect) || isAriaDisabled(targetSelect)) {
        baseSelect.value = inFlightPairValues?.base ?? baseSelect.dataset?.current ?? baseCode();
        return;
      }
      const prevBase = baseSelect.dataset?.current || baseCode();
      const nextBase = baseSelect.value;
      let nextTarget = targetSelect.value;
      if (nextBase === nextTarget) {
        nextTarget = prevBase;
        targetSelect.value = nextTarget;
      }
      if (nextBase && nextTarget && nextBase !== nextTarget) {
        switchImportPair(`${nextBase}-${nextTarget}`, { source: 'base' });
      }
    });
    targetSelect.addEventListener('change', () => {
      if (isAriaDisabled(targetSelect) || isAriaDisabled(baseSelect)) {
        targetSelect.value = inFlightPairValues?.target ?? targetSelect.dataset?.current ?? targetCode();
        return;
      }
      const prevTarget = targetSelect.dataset?.current || targetCode();
      const nextTarget = targetSelect.value;
      let nextBase = baseSelect.value;
      if (nextTarget === nextBase) {
        nextBase = prevTarget;
        baseSelect.value = nextBase;
      }
      if (nextBase && nextTarget && nextBase !== nextTarget) {
        switchImportPair(`${nextBase}-${nextTarget}`, { source: 'target' });
      }
    });
  }

  if (swapBtn) {
    swapBtn.addEventListener('click', () => {
      if (isAriaDisabled(swapBtn)) return;
      const curBase = baseSelect ? baseSelect.value : baseCode();
      const curTarget = targetSelect ? targetSelect.value : targetCode();
      if (curBase && curTarget && curBase !== curTarget) {
        switchImportPair(`${curTarget}-${curBase}`, { source: 'swap' });
      }
    });
  }

  return (pairId) => switchImportPair(pairId, { source: 'preflight' });
}

function validateImportInput(fileCtrl) {
  const link = importMode === 'link';
  const file = importMode === 'file';
  const urlInput = $('#import-url');
  const textInput = $('#import-text');
  const titleInput = $('#import-title');
  const sourceUrlInput = $('#import-source-url');
  const url = link ? (urlInput?.value.trim() || '') : '';
  const text = link ? '' : (file ? fileCtrl.getSelectedText().trim() : (textInput?.value.trim() || ''));
  const title = titleInput?.value.trim() || '';
  const sourceUrl = (!link && !file) ? (sourceUrlInput?.value.trim() || '') : '';
  if (link && !url) {
    setFieldError(urlInput, $('#import-url-error'), 'Paste a URL first, or switch to a file or pasted text.');
    return null;
  }
  if (link && url.length > MAX_URL_CHARS) {
    setFieldError(
      urlInput,
      $('#import-url-error'),
      `URL is too long (${url.length.toLocaleString()} characters — maximum is ${MAX_URL_CHARS.toLocaleString()}).`,
    );
    return null;
  }
  if (file && !text) {
    setFieldError(fileCtrl.dropzone, $('#import-file-error'), 'Drop or choose an .epub, .txt, or .md file first.');
    return null;
  }
  if (file && (fileCtrl.isChapterTooLong?.() || text.length > MAX_TEXT_CHARS)) {
    const chapterField = $('#import-chapter-field');
    const hasChapterPicker = Boolean(chapterField && !chapterField.hidden && $('#import-chapter'));
    const chapterTarget = hasChapterPicker ? $('#import-chapter') : fileCtrl.dropzone;
    const longMsg = `Selected text is too long (${text.length.toLocaleString()} characters — maximum is ${MAX_TEXT_CHARS.toLocaleString()}). Split the file into smaller parts or pick another chapter.`;
    setFieldError(chapterTarget, $('#import-file-error'), longMsg);
    return null;
  }
  if (file && fileCtrl.isChapterTooShort()) {
    const chapterField = $('#import-chapter-field');
    const hasChapterPicker = Boolean(chapterField && !chapterField.hidden && $('#import-chapter'));
    const chapterTarget = hasChapterPicker ? $('#import-chapter') : fileCtrl.dropzone;
    const shortMsg = hasChapterPicker
      ? `Selected chapter has fewer than ${MIN_SOURCE_WORDS} words. Pick another chapter.`
      : `Selected file has fewer than ${MIN_SOURCE_WORDS} words. Choose a longer file.`;
    setFieldError(chapterTarget, $('#import-file-error'), shortMsg);
    return null;
  }
  if (!link && !file && !text) {
    setFieldError(textInput, $('#import-text-error'), 'Paste the article text first.');
    return null;
  }
  if (!link && !file && text.length > MAX_TEXT_CHARS) {
    setFieldError(
      textInput,
      $('#import-text-error'),
      `Pasted text is too long (${text.length.toLocaleString()} characters — maximum is ${MAX_TEXT_CHARS.toLocaleString()}). Paste a shorter excerpt or split it into parts.`,
    );
    return null;
  }
  if (title.length > MAX_TITLE_CHARS) {
    setFieldError(
      titleInput,
      $('#import-title-error'),
      `Title is too long (${title.length.toLocaleString()} characters — maximum is ${MAX_TITLE_CHARS.toLocaleString()}).`,
    );
    return null;
  }
  if (sourceUrl.length > MAX_URL_CHARS) {
    setFieldError(
      sourceUrlInput,
      $('#import-source-url-error'),
      `Original URL is too long (${sourceUrl.length.toLocaleString()} characters — maximum is ${MAX_URL_CHARS.toLocaleString()}).`,
    );
    return null;
  }
  return { link, url, text };
}

async function submitImport({ preflightState, fileCtrl, runPreflight, resetSubmitButton }) {
  const button = $('#import-go');
  if (preflightState.submitting || preflightState.inFlight || isAriaDisabled(button)) return;
  const validated = validateImportInput(fileCtrl);
  if (!validated) return;
  preflightState.submitting = true;
  setAriaDisabled(button, true, { busy: true });
  button.innerHTML = '<span class="spinner" aria-hidden="true"></span> queueing';
  try {
    if (validated.link && preflightState.lastKey !== `link:${validated.url}`) {
      button.innerHTML = '<span class="spinner" aria-hidden="true"></span> checking…';
      const inspected = await runPreflight('link', { fromSubmit: true });
      if (!inspected) {
        preflightState.submitting = false;
        resetSubmitButton();
        return;
      }
      button.innerHTML = '<span class="spinner" aria-hidden="true"></span> queueing';
    }
    const response = await api('/api/import', {
      method: 'POST',
      body: {
        url: validated.url || null,
        text: validated.text || null,
        source_url: importMode === 'paste' ? ($('#import-source-url').value.trim() || null) : null,
        title_hint: $('#import-title').value.trim() || null,
        level: importChoice.level,
        ratio: importChoice.ratio,
        weave: importChoice.weave,
      },
    });
    $('#import-job').innerHTML = `<div data-job-detail="${escapeHtml(response.job_id)}" style="margin-top:16px"></div>`;
    const job = await api(`/api/jobs/${encodeURIComponent(response.job_id)}`);
    updateJob(job);
    button.textContent = 'Weaving in background';
    button.classList.remove('primary');
    setAriaDisabled(button, true, { busy: false });
  } catch (err) {
    toast(err.message, 'err');
    preflightState.submitting = false;
    resetSubmitButton();
  } finally {
    preflightState.submitting = false;
  }
}

export async function openImport(prefill = '', titleHint = '', opts = {}) {
  bindSwitchToPasteEvent();
  openModal(
    'Weave a lesson',
    '<div id="import-form"><div class="empty" role="status"><span class="spinner" aria-hidden="true"></span><span class="sr-only">Loading import options…</span></div></div>',
  );
  let options;
  try {
    options = await loadImportOptions();
  } catch (err) {
    $('#import-form').innerHTML = `<p class="small" style="color:var(--bad)">${escapeHtml(err.message)}</p>`;
    return;
  }

  if (opts && (opts.mode === 'link' || opts.mode === 'file' || opts.mode === 'paste')) {
    importMode = opts.mode;
  } else if (prefill) {
    importMode = 'link';
  }
  const weaveReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  const preflightState = { inFlight: false, submitting: false, lastKey: '', lastData: null };
  const noticeHtml = weaveReady ? '' : `
    <div class="llm-notice-banner" id="import-llm-banner">
      <div>
        <strong>Connect an AI model in Settings to weave links, text, or EPUBs.</strong>
        <span class="small muted">You can still import pre-woven <code>.md</code> lessons offline.</span>
      </div>
      <button type="button" class="btn sm" id="import-open-settings">Open Settings</button>
    </div>`;

  $('#import-form').innerHTML = `
    ${noticeHtml}
    ${importSourceHtml(prefill, titleHint, opts?.sourceUrl || '')}
    <div id="import-controls-host">${importControlsHtml(options)}</div>
    <div class="row"><button type="button" class="btn primary" id="import-go">Weave into ${escapeHtml(targetName())}</button>
      <span class="small muted">Best with long-form prose: essays, Wikipedia, features, book chapters.</span></div>
    <div id="import-job"></div>`;

  $('#import-open-settings')?.addEventListener('click', () => openSettings());
  wireImportControls();
  applyImportMode(importMode);

  let fileCtrl = null;
  const isFileBlocked = () => importMode === 'file'
    && Boolean(fileCtrl?.isChapterTooShort() || fileCtrl?.isChapterTooLong?.());
  const resetSubmitButton = () => {
    const button = $('#import-go');
    if (!button) return;
    if (preflightState.submitting) {
      setAriaDisabled(button, true, { busy: true });
      return;
    }
    button.classList.add('primary');
    button.textContent = `Weave into ${targetName()}`;
    setAriaDisabled(button, preflightState.inFlight || isFileBlocked(), { busy: false });
  };

  activeResetSubmitButton = resetSubmitButton;
  let runPreflight = null;
  const onSwitchPair = createPairSwitcher(preflightState, resetSubmitButton, {
    getFileCtrl: () => fileCtrl,
    getRunPreflight: () => runPreflight,
  });
  fileCtrl = createFileImportController({ applyImportMode, resetSubmitButton, findPairById });
  runPreflight = createPreflightRunner({
    preflightState,
    applyImportMode,
    resetSubmitButton,
    isFileBlocked,
    onSwitchPair,
  });

  $('#import-preview-btn')?.addEventListener('click', () => runPreflight('link'));
  $('#import-paste-preview-btn')?.addEventListener('click', () => runPreflight('paste'));

  $$('[data-way]').forEach((button) => button.addEventListener('click', () => {
    applyImportMode(button.dataset.way);
    resetSubmitButton();
  }));

  const clearPreflight = (inputSel, errSel, hostSel) => {
    clearFieldError($(inputSel), $(errSel));
    runPreflight.cancel?.();
    preflightState.lastKey = '';
    preflightState.lastData = null;
    const host = $(hostSel);
    if (host) { host.innerHTML = ''; }
    resetSubmitButton();
  };
  $('#import-url')?.addEventListener('input', () => clearPreflight('#import-url', '#import-url-error', '#import-link-preflight'));
  $('#import-text')?.addEventListener('input', () => clearPreflight('#import-text', '#import-text-error', '#import-paste-preflight'));
  $('#import-title')?.addEventListener('input', () => {
    clearFieldError($('#import-title'), $('#import-title-error'));
    resetSubmitButton();
  });
  $('#import-source-url')?.addEventListener('input', () => {
    clearFieldError($('#import-source-url'), $('#import-source-url-error'));
    resetSubmitButton();
  });
  $('#import-go').addEventListener('click', () =>
    submitImport({ preflightState, fileCtrl, runPreflight, resetSubmitButton }));
}
