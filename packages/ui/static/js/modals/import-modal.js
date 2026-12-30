import { $, $$, announce, clearFieldError, escapeHtml, syncToggleGroup } from '../lib/dom.js';
import { toast } from '../lib/toast.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { onSwitchToPaste } from '../lib/events.js';
import { logWarn } from '../lib/diag.js';
import { normalizePasteRecoveryContext } from '../lib/job-card.js';
import { statusInfo, store, switchLanguagePair } from '../lib/state.js';
import {
  baseCode,
  baseName,
  findPairById,
  getLanguagePair,
  pairLabel,
  targetCode,
  targetName,
} from '../lib/language.js';
import {
  bindPairSwitcher,
  collectLanguageProfiles,
  renderProfileOptionsHtml,
} from '../components/pair-switcher.js';
import { openModal } from '../components/overlays.js';
import { updateJob } from '../components/jobs.js';
import {
  applyImportChoice,
  getImportOptions,
  importChoice,
  importControlsHtml,
  invalidateImportOptions,
  loadImportOptions,
  wireImportControls,
} from '../components/import-controls.js';
import { buildLinkImportBody, validateImportInputValues } from '../lib/import-view-models.js';
import { openSettings } from './settings-modal.js';
import {
  createFileImportController,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
} from './import-file.js';
import {
  createPreflightRunner,
  primaryLangSubtag,
  renderPreflightResult,
  showImportFieldError,
} from './import-preflight.js';

export { findPairById, primaryLangSubtag };

let importMode = store.get('importMode', 'link');
let switchToPasteBoundWindow = null;
let activeResetSubmitButton = null;
let activeSwitchImportMode = null;
let activeSwitchRecoveryPair = null;

function resolveSupportedRecoveryPairId(pairId) {
  const clean = String(pairId || '').trim().toLowerCase();
  if (!clean) return '';
  const activeId = String(getLanguagePair()?.id || '').trim().toLowerCase();
  if (clean === activeId) return '';
  const match = findPairById(clean);
  return match?.id || '';
}

function hasRecoveryChoicePatch(recovery) {
  return Boolean(recovery.level || recovery.ratio !== null || recovery.weave);
}

function rerenderImportControlsWithChoice(recovery, options) {
  if (!options) return;
  applyImportChoice(
    { level: recovery.level, ratio: recovery.ratio, weave: recovery.weave },
    options,
  );
  const controlsHost = $('#import-controls-host');
  if (controlsHost) {
    controlsHost.innerHTML = importControlsHtml(options);
    wireImportControls();
  }
}

async function applyRecoverySettingsToOpenModal(recovery) {
  const targetPairId = resolveSupportedRecoveryPairId(recovery.languagePair);
  if (targetPairId && typeof activeSwitchRecoveryPair === 'function') {
    try {
      await activeSwitchRecoveryPair(targetPairId);
    } catch (err) {
      logWarn('import-modal', 'Failed to restore language pair during paste recovery', err);
    }
  }
  if (!hasRecoveryChoicePatch(recovery)) return;
  const cachedOptions = getImportOptions();
  if (cachedOptions) {
    rerenderImportControlsWithChoice(recovery, cachedOptions);
    return;
  }
  try {
    const loadedOptions = await loadImportOptions();
    rerenderImportControlsWithChoice(recovery, loadedOptions);
  } catch (err) {
    logWarn('import-modal', 'Failed to restore weave controls during paste recovery', err);
  }
}

function bindSwitchToPasteEvent() {
  if (typeof window === 'undefined' || switchToPasteBoundWindow === window) return;
  switchToPasteBoundWindow = window;
  onSwitchToPaste((event) => {
    const recovery = normalizePasteRecoveryContext(event?.detail);
    const modal = $('#modal');
    const form = $('#import-form');
    if (modal && !modal.hidden && form && $('#import-text')) {
      if (typeof activeSwitchImportMode === 'function') {
        activeSwitchImportMode('paste', { focusInput: false });
      } else {
        applyImportMode('paste', { focusInput: false });
        activeResetSubmitButton?.();
      }
      const jobHost = $('#import-job');
      if (jobHost) jobHost.innerHTML = '';
      const titleInput = $('#import-title');
      if (titleInput) titleInput.value = recovery.title;
      const textInput = $('#import-text');
      if (textInput) textInput.value = recovery.text;
      const srcInput = $('#import-source-url');
      if (srcInput) srcInput.value = recovery.sourceUrl;
      textInput?.focus?.();

      const targetPairId = resolveSupportedRecoveryPairId(recovery.languagePair);
      if (targetPairId && typeof activeSwitchRecoveryPair === 'function') {
        applyRecoverySettingsToOpenModal(recovery).catch((err) => {
          logWarn('import-modal', 'Failed to apply paste recovery settings', err);
        });
      } else if (hasRecoveryChoicePatch(recovery)) {
        const cachedOptions = getImportOptions();
        if (cachedOptions) {
          rerenderImportControlsWithChoice(recovery, cachedOptions);
        } else {
          applyRecoverySettingsToOpenModal(recovery).catch((err) => {
            logWarn('import-modal', 'Failed to apply paste recovery settings', err);
          });
        }
      }
      return;
    }
    openImport('', recovery.title, {
      mode: 'paste',
      sourceUrl: recovery.sourceUrl,
      text: recovery.text,
      languagePair: recovery.languagePair,
      level: recovery.level,
      ratio: recovery.ratio,
      weave: recovery.weave,
    });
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

function pasteFieldsHtml(visible, pasteText = '') {
  return `<div class="field" id="import-paste-fields" ${visible ? '' : 'hidden'}>
    <div class="row" style="justify-content:space-between;margin-bottom:4px">
      <label for="import-text" style="margin:0">Article text</label>
      <button type="button" class="btn ghost sm" id="import-paste-preview-btn">Preview text</button>
    </div>
    <textarea id="import-text" rows="9" dir="auto"
              placeholder="Copy an article from your browser and paste it here, headline and all.">${escapeHtml(pasteText)}</textarea>
    <p class="field-error" id="import-text-error" role="alert" hidden></p>
    <p class="small muted" style="margin:6px 0 0">Keep blank lines between paragraphs so each paragraph weaves cleanly.</p>
    <div id="import-paste-preflight"></div>
  </div>`;
}

function importSourceHtml(prefill, titleHint, sourceUrl = '', pasteText = '') {
  const link = importMode === 'link';
  const file = importMode === 'file';
  const paste = importMode === 'paste';
  const active = getLanguagePair();
  const activeBase = active?.base?.code || baseCode();
  const activeTarget = active?.target?.code || targetCode();
  const profiles = collectLanguageProfiles({ activePair: active });
  const baseOptions = renderProfileOptionsHtml(profiles, activeBase);
  const targetOptions = renderProfileOptionsHtml(profiles, activeTarget);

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
    ${pasteFieldsHtml(paste, pasteText)}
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

async function refreshImportAfterPairSwitch(
  preflightState,
  resetSubmitButton,
  { getFileCtrl, getRunPreflight, switchPreflightPair },
) {
  invalidateImportOptions();
  const nextOptions = await loadImportOptions();
  const controlsHost = $('#import-controls-host');
  if (controlsHost) {
    controlsHost.innerHTML = importControlsHtml(nextOptions);
    wireImportControls();
  }
  applyImportMode(importMode, { focusInput: false });
  preflightState.awaitingConfirmKey = '';
  resetSubmitButton();
  getFileCtrl()?.refreshPairState?.();
  if (preflightState.lastData && preflightState.lastData.mode === importMode) {
    const lastMode = preflightState.lastData.mode;
    const shouldReinspect = lastMode === 'link'
      || (lastMode === 'paste' && Boolean($('#import-source-url')?.value.trim()));
    const runPreflight = getRunPreflight();
    if (shouldReinspect && typeof runPreflight === 'function') {
      await runPreflight(lastMode);
    } else {
      const model = renderPreflightResult(lastMode, preflightState.lastData.inspected, {
        silent: true,
        onSwitchPair: switchPreflightPair,
      });
      preflightState.lastData = { ...preflightState.lastData, model };
    }
  }
  announce(`Active language pair switched to ${pairLabel(getLanguagePair())}`);
}

function createPairSwitcher(
  preflightState,
  resetSubmitButton,
  { getFileCtrl = () => null, getRunPreflight = () => null } = {},
) {
  const baseSelect = $('#import-pair-base');
  const targetSelect = $('#import-pair-target');
  const swapButton = $('#import-pair-swap');
  let switcher = null;
  const switchPreflightPair = (pairId) => switcher.switchTo(pairId, { source: 'preflight' });
  const switchRecoveryPair = (pairId) => switcher.switchTo(pairId, { source: 'recovery' });

  switcher = bindPairSwitcher({
    baseSelect,
    targetSelect,
    swapButton,
    onAfterSwitch: () => refreshImportAfterPairSwitch(preflightState, resetSubmitButton, {
      getFileCtrl,
      getRunPreflight,
      switchPreflightPair,
    }),
    onError: (err, _pairId, meta) => {
      if (meta?.source === 'recovery') {
        logWarn('import-modal', 'Failed to switch language pair during recovery', err);
        return;
      }
      logWarn('import-modal', 'Failed to switch language pair in import modal', err, meta?.source ? { source: meta.source } : null);
      toast(err.message, 'err');
    },
    onFinally: ({ meta }) => {
      if (meta?.source === 'preflight') {
        const target = baseSelect || targetSelect || $('#import-go');
        if (target && !target.disabled && typeof target.focus === 'function') {
          target.focus();
        }
      }
    },
  });

  return { switchPreflightPair, switchRecoveryPair };
}

function validateImportInput(fileCtrl) {
  const isFile = importMode === 'file';
  const urlInput = $('#import-url');
  const textInput = $('#import-text');
  const titleInput = $('#import-title');
  const sourceUrlInput = $('#import-source-url');
  const chapterField = $('#import-chapter-field');
  const chapterSelect = $('#import-chapter');
  const hasChapterPicker = Boolean(chapterField && !chapterField.hidden && chapterSelect);
  const rawText = isFile ? fileCtrl.getSelectedText() : textInput?.value;
  const validated = validateImportInputValues(importMode, {
    url: urlInput?.value,
    text: rawText,
    title: titleInput?.value,
    sourceUrl: sourceUrlInput?.value,
    hasChapterPicker,
    isChapterTooLong: isFile ? Boolean(fileCtrl.isChapterTooLong?.()) : false,
    isChapterTooShort: isFile ? Boolean(fileCtrl.isChapterTooShort?.()) : undefined,
  });
  if (!validated.ok) {
    const fileInput = (hasChapterPicker && String(rawText || '').trim()) ? chapterSelect : fileCtrl.dropzone;
    showImportFieldError(validated.field, validated.message, {
      urlInput,
      urlError: $('#import-url-error'),
      fileInput,
      fileError: $('#import-file-error'),
      textInput,
      textError: $('#import-text-error'),
      titleInput,
      titleError: $('#import-title-error'),
      sourceUrlInput,
      sourceUrlError: $('#import-source-url-error'),
    });
    return null;
  }
  return { link: validated.isLink, url: validated.url, text: validated.text };
}

async function submitImport({ preflightState, fileCtrl, runPreflight, resetSubmitButton }) {
  const button = $('#import-go');
  if (preflightState.submitting || preflightState.checkingForSubmit || preflightState.inFlight || isAriaDisabled(button)) return;
  const validated = validateImportInput(fileCtrl);
  if (!validated) return;
  const submitMode = importMode;
  const submitSeq = preflightState.modeSeq;
  const linkPreflightKey = validated.link ? `link:${validated.url}` : '';
  const hasFreshLinkPreflight = validated.link
    && preflightState.lastKey === linkPreflightKey
    && preflightState.lastData?.mode === 'link';
  if (validated.link && !hasFreshLinkPreflight) {
    preflightState.checkingForSubmit = true;
    setAriaDisabled(button, true, { busy: true });
    button.innerHTML = '<span class="spinner" aria-hidden="true"></span> checking…';
    let inspected;
    try {
      inspected = await runPreflight('link', { fromSubmit: true });
    } finally {
      if (preflightState.modeSeq === submitSeq) preflightState.checkingForSubmit = false;
    }
    if (importMode !== submitMode || preflightState.modeSeq !== submitSeq) return;
    if (!inspected) {
      preflightState.awaitingConfirmKey = '';
      resetSubmitButton();
      return;
    }
    const model = preflightState.lastData?.model;
    if (model?.requiresConfirmation) {
      preflightState.awaitingConfirmKey = linkPreflightKey;
      resetSubmitButton();
      if (model.pauseAnnouncement) {
        announce(model.pauseAnnouncement, { politeness: 'polite' });
      }
      return;
    }
  }
  if (importMode !== submitMode || preflightState.modeSeq !== submitSeq) return;
  preflightState.submitting = true;
  setAriaDisabled(button, true, { busy: true });
  button.innerHTML = '<span class="spinner" aria-hidden="true"></span> queueing';
  try {
    preflightState.awaitingConfirmKey = '';
    const titleHint = $('#import-title').value.trim();
    const requestBody = validated.link
      ? buildLinkImportBody(validated.url, preflightState.lastData?.inspected, {
        titleHint,
        level: importChoice.level,
        ratio: importChoice.ratio,
        weave: importChoice.weave,
      })
      : {
        url: null,
        text: validated.text || null,
        source_url: importMode === 'paste' ? ($('#import-source-url').value.trim() || null) : null,
        title_hint: titleHint || null,
        level: importChoice.level,
        ratio: importChoice.ratio,
        weave: importChoice.weave,
      };
    const response = await api('/api/import', {
      method: 'POST',
      body: requestBody,
    });
    $('#import-job').innerHTML = `<div data-job-detail="${escapeHtml(response.job_id)}" style="margin-top:16px"></div>`;
    const job = await api(`/api/jobs/${encodeURIComponent(response.job_id)}`);
    updateJob(job);
    button.textContent = 'Weaving in background';
    button.classList.remove('primary');
    setAriaDisabled(button, true, { busy: false });
  } catch (err) {
    logWarn('import-modal', 'Failed to submit lesson import', err, { mode: submitMode });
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
  const recoveryPairId = resolveSupportedRecoveryPairId(opts?.languagePair);
  if (recoveryPairId) {
    try {
      await switchLanguagePair(recoveryPairId);
      invalidateImportOptions();
    } catch (err) {
      logWarn('import-modal', 'Failed to restore language pair when opening import modal', err);
    }
  }
  let options;
  try {
    options = await loadImportOptions();
  } catch (err) {
    logWarn('import-modal', 'Failed to load import options', err);
    const msg = err?.message || 'Failed to load import options.';
    $('#import-form').innerHTML = `<p class="small" role="alert" style="color:var(--bad)">${escapeHtml(msg)}</p>`;
    announce(msg, { politeness: 'assertive' });
    return;
  }

  const recoveryChoice = normalizePasteRecoveryContext(opts);
  if (hasRecoveryChoicePatch(recoveryChoice)) {
    applyImportChoice(
      { level: recoveryChoice.level, ratio: recoveryChoice.ratio, weave: recoveryChoice.weave },
      options,
    );
  }

  if (opts && (opts.mode === 'link' || opts.mode === 'file' || opts.mode === 'paste')) {
    importMode = opts.mode;
  } else if (prefill) {
    importMode = 'link';
  }
  const pasteText = typeof opts?.text === 'string' ? opts.text : '';
  const sourceUrl = typeof opts?.sourceUrl === 'string' ? opts.sourceUrl : '';
  const weaveReady = Boolean(statusInfo?.llm?.weave?.ready || statusInfo?.llm?.ready);
  const preflightState = {
    inFlight: false,
    checkingForSubmit: false,
    submitting: false,
    modeSeq: 0,
    lastKey: '',
    lastData: null,
    awaitingConfirmKey: '',
  };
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
    ${importSourceHtml(prefill, titleHint, sourceUrl, pasteText)}
    <div id="import-controls-host">${importControlsHtml(options)}</div>
    <div class="row"><button type="button" class="btn primary" id="import-go">Weave into ${escapeHtml(targetName())}</button>
      <span class="small muted">Best with long-form prose: essays, Wikipedia, features, book chapters.</span></div>
    <div id="import-job"></div>`;

  if (opts && Object.prototype.hasOwnProperty.call(opts, 'text')) {
    const textInput = $('#import-text');
    if (textInput) textInput.value = pasteText;
  }
  if (opts && Object.prototype.hasOwnProperty.call(opts, 'sourceUrl')) {
    const srcInput = $('#import-source-url');
    if (srcInput) srcInput.value = sourceUrl;
  }
  if (titleHint !== undefined) {
    const titleInput = $('#import-title');
    if (titleInput && titleInput.value !== titleHint) titleInput.value = titleHint;
  }

  $('#import-open-settings')?.addEventListener('click', () => openSettings());
  wireImportControls();
  applyImportMode(importMode);
  if (importMode === 'paste' && pasteText) {
    $('#import-text')?.focus?.();
  }

  let fileCtrl = null;
  const isFileBlocked = () => importMode === 'file'
    && Boolean(fileCtrl?.isChapterTooShort() || fileCtrl?.isChapterTooLong?.());
  const resetSubmitButton = () => {
    const button = $('#import-go');
    if (!button) return;
    if (preflightState.submitting || preflightState.checkingForSubmit) {
      setAriaDisabled(button, true, { busy: true });
      return;
    }
    const currentLinkKey = `link:${$('#import-url')?.value.trim() || ''}`;
    const isPausedLinkConfirm = importMode === 'link'
      && Boolean(preflightState.awaitingConfirmKey)
      && preflightState.awaitingConfirmKey === currentLinkKey;
    button.classList.add('primary');
    button.textContent = isPausedLinkConfirm ? 'Weave anyway' : `Weave into ${targetName()}`;
    setAriaDisabled(button, preflightState.inFlight || isFileBlocked(), { busy: false });
  };

  let runPreflight = null;
  const clearPreflightState = () => {
    runPreflight?.cancel?.();
    preflightState.inFlight = false;
    preflightState.checkingForSubmit = false;
    preflightState.lastKey = '';
    preflightState.lastData = null;
    preflightState.awaitingConfirmKey = '';
    for (const sel of ['#import-link-preflight', '#import-paste-preflight']) {
      const host = $(sel);
      if (host) {
        host.innerHTML = '';
        host.hidden = true;
      }
    }
  };
  const switchImportMode = (mode, modeOpts) => {
    preflightState.modeSeq += 1;
    clearPreflightState();
    applyImportMode(mode, modeOpts);
    resetSubmitButton();
  };

  activeResetSubmitButton = resetSubmitButton;
  activeSwitchImportMode = switchImportMode;
  const { switchPreflightPair: onSwitchPair, switchRecoveryPair } = createPairSwitcher(preflightState, resetSubmitButton, {
    getFileCtrl: () => fileCtrl,
    getRunPreflight: () => runPreflight,
  });
  activeSwitchRecoveryPair = switchRecoveryPair;
  fileCtrl = createFileImportController({
    applyImportMode,
    switchImportMode,
    resetSubmitButton,
    findPairById,
  });
  runPreflight = createPreflightRunner({
    preflightState,
    applyImportMode,
    switchImportMode,
    resetSubmitButton,
    isFileBlocked,
    onSwitchPair,
  });

  $('#import-preview-btn')?.addEventListener('click', () => {
    preflightState.awaitingConfirmKey = '';
    resetSubmitButton();
    return runPreflight('link');
  });
  $('#import-paste-preview-btn')?.addEventListener('click', () => runPreflight('paste'));

  $$('[data-way]').forEach((button) => button.addEventListener('click', () => {
    switchImportMode(button.dataset.way);
  }));

  const clearPreflight = (inputSel, errSel, hostSel) => {
    clearFieldError($(inputSel), $(errSel));
    runPreflight.cancel?.();
    preflightState.lastKey = '';
    preflightState.lastData = null;
    preflightState.awaitingConfirmKey = '';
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
