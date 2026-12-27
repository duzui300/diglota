import { $, announce, clearFieldError, escapeHtml, setFieldError } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { closeModal } from '../components/overlays.js';
import { baseCode, baseName, getAllSupportedPairs, getLanguagePair, pairLabel, targetCode } from '../lib/language.js';
import { findMatchingLanguagePair, primaryLangSubtag } from '../lib/text-utils.js';

export const MAX_TEXT_CHARS = 500_000;
export const MAX_TITLE_CHARS = 400;
export const MAX_URL_CHARS = 2048;

export { primaryLangSubtag };

export function findPairById(pairId) {
  const id = String(pairId || '').trim().toLowerCase();
  if (!id) return null;
  const hit = getAllSupportedPairs().find((p) => String(p.id || '').toLowerCase() === id);
  if (hit) return hit;
  const active = getLanguagePair();
  return active && String(active.id || '').toLowerCase() === id ? active : null;
}

export function preflightHostFor(mode) {
  return mode === 'paste' ? $('#import-paste-preflight') : $('#import-link-preflight');
}

function buildLangMismatchHtml(detectedLang) {
  const detectedSubtag = primaryLangSubtag(detectedLang);
  const activeBaseSubtag = primaryLangSubtag(baseCode());
  if (!detectedSubtag || !activeBaseSubtag || detectedSubtag === activeBaseSubtag) return '';
  const matchingPair = findMatchingLanguagePair(detectedLang, baseCode(), targetCode(), getAllSupportedPairs());
  const switchBtn = matchingPair
    ? `<button type="button" class="btn sm" data-preflight-switch-pair="${escapeHtml(matchingPair.id)}">Switch to ${escapeHtml(pairLabel(matchingPair))}</button>`
    : '';
  return `
    <div class="import-lang-mismatch">
      <span>This article looks like <strong>${escapeHtml(detectedLang)}</strong>, but your active pair starts from <strong>${escapeHtml(baseName())}</strong> (${escapeHtml(pairLabel(getLanguagePair()))}).</span>
      ${switchBtn}
    </div>`;
}

function buildDuplicateNoticeHtml(duplicate) {
  if (!duplicate || !duplicate.slug) return '';
  const title = duplicate.title || duplicate.slug;
  return `
    <div class="panel duplicate import-duplicate-notice">
      <h3>Already in your library</h3>
      <p class="panel-sub">Matches <a href="#/read/${encodeURIComponent(duplicate.slug)}" data-import-open-duplicate>${escapeHtml(title)}</a>. You can still weave a new copy.</p>
    </div>`;
}

export function renderPreflightResult(mode, inspected, { silent = false } = {}) {
  const host = preflightHostFor(mode);
  if (!host) return;
  if (!inspected) {
    host.innerHTML = '';
    return;
  }
  const title = inspected.title || 'Untitled';
  const words = Number(inspected.words || 0);
  const paragraphs = Number(inspected.paragraphs || 0);
  const warnings = Array.isArray(inspected.warnings) ? inspected.warnings.filter(Boolean) : [];
  const warningsHtml = warnings.length
    ? `<div class="import-preflight-warnings">${warnings.map((w) => `<div>${escapeHtml(w)}</div>`).join('')}</div>`
    : '';
  const mismatchHtml = buildLangMismatchHtml(inspected.lang);
  const duplicateHtml = buildDuplicateNoticeHtml(inspected.duplicate);
  host.hidden = false;
  host.innerHTML = `
    <div class="import-preflight-card" data-preflight-ok="1">
      <h3 class="import-preflight-title">${escapeHtml(title)}</h3>
      <div class="import-preflight-meta">${words.toLocaleString()} words · ${paragraphs} paragraphs · Ready to weave</div>
      ${inspected.excerpt ? `<p class="import-preflight-excerpt">${escapeHtml(inspected.excerpt)}</p>` : ''}
      ${warningsHtml}
    </div>
    ${mismatchHtml}
    ${duplicateHtml}`;

  if (!silent) {
    const warningsNote = warnings.length
      ? ` ${warnings.join(' ')}`
      : '';
    const mismatchNote = mismatchHtml
      ? ` Detected ${inspected.lang}, which differs from your active base language ${baseName()}.`
      : '';
    const duplicateNote = inspected.duplicate?.slug
      ? ` Already in your library: matches ${inspected.duplicate.title || inspected.duplicate.slug}.`
      : '';
    announce(
      `${title}: ${words.toLocaleString()} words, ${paragraphs} paragraphs, ready to weave.${warningsNote}${mismatchNote}${duplicateNote}`,
      { politeness: 'polite' },
    );
  }

  const switchBtn = $('[data-preflight-switch-pair]', host);
  if (switchBtn) {
    switchBtn.addEventListener('click', () => {
      const pairSelect = $('#import-pair-select');
      if (pairSelect) {
        if (pairSelect.dataset) pairSelect.dataset.switchSource = 'preflight';
        pairSelect.value = switchBtn.dataset.preflightSwitchPair;
        pairSelect.dispatchEvent(new Event('change'));
      }
    });
  }
  const dupLink = $('[data-import-open-duplicate]', host);
  if (dupLink) {
    dupLink.addEventListener('click', () => closeModal());
  }
}

export function renderPreflightError(mode, err, failedUrl, { applyImportMode, resetSubmitButton }) {
  const host = preflightHostFor(mode);
  if (!host) return;
  const message = err?.message || 'Could not inspect this article.';
  host.hidden = false;
  host.innerHTML = `
    <div class="import-preflight-card is-error">
      <p class="small" style="margin:0;color:var(--bad)">${escapeHtml(message)}</p>
      ${mode === 'link' ? '<div class="row" style="margin-top:8px"><button type="button" class="btn sm" id="import-preflight-paste">Switch to Paste</button></div>' : ''}
    </div>`;
  announce(message, { politeness: 'assertive' });
  const pasteBtn = $('#import-preflight-paste', host);
  if (pasteBtn) {
    pasteBtn.addEventListener('click', () => {
      applyImportMode('paste');
      const srcInput = $('#import-source-url');
      if (srcInput && failedUrl) srcInput.value = failedUrl;
      resetSubmitButton();
      $('#import-text')?.focus();
    });
  }
}

function readPreflightInputs(mode) {
  const isLink = mode === 'link';
  const urlInput = $('#import-url');
  const textInput = $('#import-text');
  const titleInput = $('#import-title');
  const sourceUrlInput = $('#import-source-url');
  const url = isLink ? (urlInput?.value.trim() || '') : '';
  const text = isLink ? '' : (textInput?.value.trim() || '');
  const title = titleInput?.value.trim() || '';
  const sourceUrl = isLink ? '' : (sourceUrlInput?.value.trim() || '');
  if (isLink && !url) {
    setFieldError(urlInput, $('#import-url-error'), 'Paste a URL first, or switch to a file or pasted text.');
    return null;
  }
  if (isLink && url.length > MAX_URL_CHARS) {
    setFieldError(
      urlInput,
      $('#import-url-error'),
      `URL is too long (${url.length.toLocaleString()} characters — maximum is ${MAX_URL_CHARS.toLocaleString()}).`,
    );
    return null;
  }
  if (!isLink && !text) {
    setFieldError(textInput, $('#import-text-error'), 'Paste the article text first.');
    return null;
  }
  if (!isLink && text.length > MAX_TEXT_CHARS) {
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
  clearFieldError(urlInput, $('#import-url-error'));
  clearFieldError(textInput, $('#import-text-error'));
  clearFieldError(titleInput, $('#import-title-error'));
  clearFieldError(sourceUrlInput, $('#import-source-url-error'));
  return { isLink, url, text };
}

function setPreflightLoading(mode, previewBtn, submitBtn, fromSubmit) {
  if (previewBtn) {
    setAriaDisabled(previewBtn, true, { busy: true });
    previewBtn.innerHTML = '<span class="spinner" aria-hidden="true"></span> checking…';
  }
  if (submitBtn && !fromSubmit) setAriaDisabled(submitBtn, true, { busy: true });
  const host = preflightHostFor(mode);
  if (host) {
    host.hidden = false;
    host.innerHTML = '<div class="import-preflight-card"><span class="spinner" aria-hidden="true"></span> Inspecting article…</div>';
  }
  announce('Inspecting article…', { politeness: 'polite' });
}

export function createPreflightRunner({ preflightState, applyImportMode, resetSubmitButton, isFileBlocked }) {
  let preflightSeq = 0;
  let activeController = null;
  let activePreviewBtn = null;
  let activePrevLabel = '';

  const cancel = () => {
    preflightSeq += 1;
    if (activeController) {
      try { activeController.abort(); } catch {}
      activeController = null;
    }
    preflightState.inFlight = false;
    if (activePreviewBtn) {
      setAriaDisabled(activePreviewBtn, false, { busy: false });
      activePreviewBtn.textContent = activePrevLabel;
      activePreviewBtn = null;
      activePrevLabel = '';
    }
  };

  const run = async (mode, { fromSubmit = false } = {}) => {
    const inputs = readPreflightInputs(mode);
    if (!inputs) return null;

    cancel();
    const seq = ++preflightSeq;
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    activeController = controller;

    const { isLink, url, text } = inputs;
    const previewBtn = isLink ? $('#import-preview-btn') : $('#import-paste-preview-btn');
    const prevLabel = previewBtn ? previewBtn.textContent : '';
    activePreviewBtn = previewBtn;
    activePrevLabel = prevLabel;
    const submitBtn = $('#import-go');
    const submitWasDisabled = submitBtn ? isAriaDisabled(submitBtn) : false;
    preflightState.inFlight = true;
    setPreflightLoading(mode, previewBtn, submitBtn, fromSubmit);
    try {
      const inspected = await api('/api/import/inspect', {
        method: 'POST',
        ...(controller ? { signal: controller.signal } : {}),
        body: {
          url: isLink ? url : null,
          text: isLink ? null : text,
          source_url: isLink ? null : ($('#import-source-url')?.value.trim() || null),
          title_hint: $('#import-title')?.value.trim() || null,
        },
      });
      if (seq !== preflightSeq) return null;
      preflightState.lastKey = isLink ? `link:${url}` : `paste:${text.slice(0, 200)}:${text.length}`;
      preflightState.lastData = { mode, inspected };
      renderPreflightResult(mode, inspected);
      return inspected;
    } catch (err) {
      if (err?.name === 'AbortError' || seq !== preflightSeq) return null;
      preflightState.lastKey = '';
      preflightState.lastData = null;
      renderPreflightError(mode, err, url, { applyImportMode, resetSubmitButton });
      return null;
    } finally {
      if (seq === preflightSeq) {
        if (activeController === controller) activeController = null;
        preflightState.inFlight = false;
        if (previewBtn) {
          setAriaDisabled(previewBtn, false, { busy: false });
          previewBtn.textContent = prevLabel;
        }
        activePreviewBtn = null;
        activePrevLabel = '';
        if (submitBtn && !fromSubmit && !submitWasDisabled) {
          setAriaDisabled(submitBtn, Boolean(preflightState.submitting) || isFileBlocked(), { busy: false });
        }
      }
    }
  };

  run.cancel = cancel;
  return run;
}
