import { $, announce, clearFieldError, setFieldError } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { closeModal } from '../components/overlays.js';
import { findPairById, getAllSupportedPairs, getLanguagePair } from '../lib/language.js';
import { primaryLangSubtag } from '../lib/text-utils.js';
import {
  buildPreflightErrorModel,
  buildPreflightResultModel,
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
  validatePreflightInputValues,
} from '../lib/import-view-models.js';

export { findPairById, MAX_TEXT_CHARS, MAX_TITLE_CHARS, MAX_URL_CHARS, primaryLangSubtag };

export function preflightHostFor(mode, els = null) {
  if (mode === 'paste') return els?.pastePreflight || $('#import-paste-preflight');
  return els?.linkPreflight || $('#import-link-preflight');
}

function bindPreflightResultActions(host, onSwitchPair) {
  const switchBtn = $('[data-preflight-switch-pair]', host);
  if (switchBtn && typeof onSwitchPair === 'function') {
    switchBtn.addEventListener('click', () => {
      const targetPairId = switchBtn.dataset?.preflightSwitchPair;
      if (targetPairId) onSwitchPair(targetPairId);
    });
  }
  const dupLink = $('[data-import-open-duplicate]', host);
  if (dupLink) {
    dupLink.addEventListener('click', () => closeModal());
  }
}

export function renderPreflightResult(
  mode,
  inspected,
  { silent = false, onSwitchPair = null, host: explicitHost = null } = {},
) {
  const model = buildPreflightResultModel(inspected, {
    activePair: getLanguagePair(),
    supportedPairs: getAllSupportedPairs(),
  });
  const host = explicitHost || preflightHostFor(mode);
  if (!host) return model;
  if (!model) {
    host.innerHTML = '';
    return null;
  }
  host.hidden = false;
  host.innerHTML = model.html;
  if (!silent) {
    announce(model.announcement, { politeness: 'polite' });
  }
  bindPreflightResultActions(host, onSwitchPair);
  return model;
}

export function renderPreflightError(
  mode,
  err,
  failedUrl,
  { applyImportMode, switchImportMode = null, resetSubmitButton, host: explicitHost = null, els = null } = {},
) {
  const host = explicitHost || preflightHostFor(mode, els);
  if (!host) return;
  const model = buildPreflightErrorModel(mode, err);
  host.hidden = false;
  host.innerHTML = model.html;
  announce(model.announcement, { politeness: 'assertive' });
  const pasteBtn = $('#import-preflight-paste', host);
  if (!pasteBtn) return;
  pasteBtn.addEventListener('click', () => {
    if (typeof switchImportMode === 'function') {
      switchImportMode('paste');
    } else {
      applyImportMode?.('paste');
      resetSubmitButton?.();
    }
    const srcInput = els?.sourceUrlInput || $('#import-source-url');
    if (srcInput && failedUrl) srcInput.value = failedUrl;
    (els?.textInput || $('#import-text'))?.focus();
  });
}

function resolvePreflightBindings(explicitEls) {
  if (explicitEls) return explicitEls;
  return {
    urlInput: $('#import-url'),
    urlError: $('#import-url-error'),
    textInput: $('#import-text'),
    textError: $('#import-text-error'),
    titleInput: $('#import-title'),
    titleError: $('#import-title-error'),
    sourceUrlInput: $('#import-source-url'),
    sourceUrlError: $('#import-source-url-error'),
    linkPreviewBtn: $('#import-preview-btn'),
    pastePreviewBtn: $('#import-paste-preview-btn'),
    linkPreflight: $('#import-link-preflight'),
    pastePreflight: $('#import-paste-preflight'),
    submitBtn: $('#import-go'),
  };
}

function clearPreflightFieldErrors(els) {
  clearFieldError(els.urlInput, els.urlError);
  clearFieldError(els.textInput, els.textError);
  clearFieldError(els.titleInput, els.titleError);
  clearFieldError(els.sourceUrlInput, els.sourceUrlError);
}

export function showImportFieldError(field, message, els) {
  const targets = {
    url: [els.urlInput, els.urlError],
    file: [els.fileInput, els.fileError],
    text: [els.textInput, els.textError],
    title: [els.titleInput, els.titleError],
    sourceUrl: [els.sourceUrlInput, els.sourceUrlError],
  };
  const pair = targets[field];
  if (pair) setFieldError(pair[0], pair[1], message);
}

function readPreflightInputs(mode, els) {
  const validated = validatePreflightInputValues(mode, {
    url: els.urlInput?.value,
    text: els.textInput?.value,
    title: els.titleInput?.value,
    sourceUrl: els.sourceUrlInput?.value,
  });
  if (!validated.ok) {
    showImportFieldError(validated.field, validated.message, els);
    return null;
  }
  clearPreflightFieldErrors(els);
  return validated;
}

function setPreflightLoading(mode, previewBtn, submitBtn, fromSubmit, els) {
  if (previewBtn) {
    setAriaDisabled(previewBtn, true, { busy: true });
    previewBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span> checking…';
  }
  if (submitBtn && !fromSubmit) setAriaDisabled(submitBtn, true, { busy: true });
  const host = preflightHostFor(mode, els);
  if (host) {
    host.hidden = false;
    host.innerHTML = '<div class="import-preflight-card"><span class="spinner" aria-hidden="true"></span> Inspecting article…</div>';
  }
  announce('Inspecting article…', { politeness: 'polite' });
}

function buildInspectRequestBody(inputs) {
  return {
    url: inputs.isLink ? inputs.url : null,
    text: inputs.isLink ? null : inputs.text,
    source_url: inputs.isLink ? null : (inputs.sourceUrl || null),
    title_hint: inputs.title || null,
  };
}

function buildPreflightCacheKey(inputs) {
  return inputs.isLink
    ? `link:${inputs.url}`
    : `paste:${inputs.text.slice(0, 200)}:${inputs.text.length}`;
}

function restorePreviewButton(runner) {
  if (!runner.activePreviewBtn) return;
  setAriaDisabled(runner.activePreviewBtn, false, { busy: false });
  runner.activePreviewBtn.textContent = runner.activePrevLabel;
  runner.activePreviewBtn = null;
  runner.activePrevLabel = '';
}

function abortActivePreflight(runner, preflightState) {
  runner.seq += 1;
  if (runner.controller) {
    try { runner.controller.abort(); } catch {}
    runner.controller = null;
  }
  preflightState.inFlight = false;
  restorePreviewButton(runner);
}

function finalizePreflightRun(runner, preflightState, context) {
  if (context.seq !== runner.seq) return;
  if (runner.controller === context.controller) runner.controller = null;
  preflightState.inFlight = false;
  restorePreviewButton(runner);
  if (context.submitBtn && !context.fromSubmit && !context.submitWasDisabled) {
    setAriaDisabled(context.submitBtn, Boolean(preflightState.submitting) || context.isFileBlocked(), { busy: false });
  }
}

export function createPreflightRunner({
  preflightState,
  applyImportMode,
  switchImportMode = null,
  resetSubmitButton,
  isFileBlocked,
  onSwitchPair = null,
  els: scopedEls = null,
}) {
  const runner = {
    seq: 0,
    controller: null,
    activePreviewBtn: null,
    activePrevLabel: '',
  };

  const cancel = () => abortActivePreflight(runner, preflightState);

  const run = async (mode, { fromSubmit = false } = {}) => {
    const els = resolvePreflightBindings(scopedEls);
    const inputs = readPreflightInputs(mode, els);
    if (!inputs) return null;

    cancel();
    const seq = ++runner.seq;
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    runner.controller = controller;
    const previewBtn = inputs.isLink ? els.linkPreviewBtn : els.pastePreviewBtn;
    runner.activePreviewBtn = previewBtn;
    runner.activePrevLabel = previewBtn ? previewBtn.textContent : '';
    const submitBtn = els.submitBtn;
    const submitWasDisabled = submitBtn ? isAriaDisabled(submitBtn) : false;

    preflightState.inFlight = true;
    setPreflightLoading(mode, previewBtn, submitBtn, fromSubmit, els);
    try {
      const inspected = await api('/api/import/inspect', {
        method: 'POST',
        ...(controller ? { signal: controller.signal } : {}),
        body: buildInspectRequestBody(inputs),
      });
      if (seq !== runner.seq) return null;
      const model = renderPreflightResult(mode, inspected, {
        silent: fromSubmit,
        onSwitchPair,
        host: preflightHostFor(mode, els),
      });
      preflightState.lastKey = buildPreflightCacheKey(inputs);
      preflightState.lastData = { mode, inspected, model };
      return inspected;
    } catch (err) {
      if (err?.name === 'AbortError' || seq !== runner.seq) return null;
      logWarn('import-preflight', 'Import preflight inspection failed', err, { mode });
      preflightState.lastKey = '';
      preflightState.lastData = null;
      renderPreflightError(mode, err, inputs.url, {
        applyImportMode,
        switchImportMode,
        resetSubmitButton,
        host: preflightHostFor(mode, els),
        els,
      });
      return null;
    } finally {
      finalizePreflightRun(runner, preflightState, {
        seq,
        controller,
        submitBtn,
        fromSubmit,
        submitWasDisabled,
        isFileBlocked,
      });
    }
  };

  run.cancel = cancel;
  return run;
}
