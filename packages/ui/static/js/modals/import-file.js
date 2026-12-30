import { $, announce, clearFieldError, escapeHtml } from '../lib/dom.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { toast } from '../lib/toast.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { emitLibraryChanged } from '../lib/events.js';
import { switchLanguagePair } from '../lib/state.js';
import { getLanguagePair } from '../lib/language.js';
import { buildShareWarnings } from '../lib/share-warnings.js';
import {
  buildChapterOptionsHtml,
  buildChapterSelectionModel,
  buildDiglotCalloutModel,
  buildFileStatusText,
  MAX_TEXT_CHARS,
  MAX_TITLE_CHARS,
  MAX_URL_CHARS,
  MIN_SOURCE_WORDS,
} from '../lib/import-view-models.js';
import { closeModal } from '../components/overlays.js';

export { MAX_TEXT_CHARS, MAX_TITLE_CHARS, MAX_URL_CHARS, MIN_SOURCE_WORDS };

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = '';
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export async function doOfflineDiglotImport(
  btn,
  rawText,
  { switchPair = false, lessonPairId = null, siblingButtons = null } = {},
) {
  if (isAriaDisabled(btn)) return;
  const orig = btn.textContent;
  const containerButtons = btn?.closest?.('.diglot-offline-banner')?.querySelectorAll?.('button');
  const buttons = Array.from(new Set([
    ...(Array.isArray(siblingButtons) ? siblingButtons : []),
    ...(containerButtons ? Array.from(containerButtons) : []),
    btn,
    $('#import-diglot-switch'),
    $('#import-diglot-direct'),
  ].filter(Boolean)));
  if (buttons.some((item) => isAriaDisabled(item))) return;
  for (const item of buttons) setAriaDisabled(item, true, { busy: true });
  btn.innerHTML = '<span class="spinner" aria-hidden="true"></span> importing';
  try {
    const res = await api('/api/share/import', { method: 'POST', body: { text: rawText } });
    if (switchPair && lessonPairId) {
      await switchLanguagePair(lessonPairId);
    }
    closeModal();
    toast(`Added “${res.title}” to your library`, 'ok');
    emitLibraryChanged();
    location.hash = `#/read/${encodeURIComponent(res.slug)}`;
  } catch (err) {
    logWarn('import-file', 'Failed to import shared lesson file', err, lessonPairId ? { pair: lessonPairId } : null);
    for (const item of buttons) setAriaDisabled(item, false, { busy: false });
    btn.textContent = orig;
    toast(err.message, 'err');
  }
}

function bindDiglotCalloutActions(diglotCallout, rawText, lessonPairId) {
  const switchBtn = $('#import-diglot-switch', diglotCallout);
  if (switchBtn) {
    switchBtn.addEventListener('click', () => {
      if (isAriaDisabled(switchBtn)) return;
      doOfflineDiglotImport(switchBtn, rawText, { switchPair: true, lessonPairId });
    });
  }
  const directBtn = $('#import-diglot-direct', diglotCallout);
  if (directBtn) {
    directBtn.addEventListener('click', () => {
      if (isAriaDisabled(directBtn)) return;
      doOfflineDiglotImport(directBtn, rawText, { switchPair: false, lessonPairId });
    });
  }
  const dupLink = $('.panel.duplicate a', diglotCallout);
  if (dupLink) {
    dupLink.addEventListener('click', () => closeModal());
  }
}

function clearDiglotCallout(diglotCallout) {
  if (!diglotCallout) return;
  diglotCallout.hidden = true;
  diglotCallout.innerHTML = '';
}

function paintDiglotCallout(diglotCallout, inspectedShare, rawText, findPairById, { silent = false } = {}) {
  if (!diglotCallout) return;
  const model = buildDiglotCalloutModel(inspectedShare, {
    activePair: getLanguagePair(),
    findPairById,
    renderWarnings: buildShareWarnings,
  });
  if (!model) {
    clearDiglotCallout(diglotCallout);
    return;
  }
  diglotCallout.hidden = false;
  diglotCallout.innerHTML = model.html;
  if (!silent) {
    announce(model.announcement, { politeness: 'polite' });
  }
  bindDiglotCalloutActions(diglotCallout, rawText, model.lessonPairId);
}

async function renderDiglotCallout(
  diglotCallout,
  rawText,
  state,
  findPairById,
  { signal = null, isCurrent = () => true } = {},
) {
  let inspectedShare = null;
  try {
    inspectedShare = await api('/api/transfer/inspect', {
      method: 'POST',
      ...(signal ? { signal } : {}),
      body: { text: rawText },
    });
  } catch (err) {
    if (err?.name === 'AbortError' || !isCurrent()) return;
    logWarn('import-file', 'Failed to inspect shared lesson file', err);
    inspectedShare = null;
  }
  if (!isCurrent()) return;
  if (!inspectedShare?.ok) {
    state.inspectedShare = null;
    state.inspectedShareText = '';
    clearDiglotCallout(diglotCallout);
    return;
  }
  state.inspectedShare = inspectedShare;
  state.inspectedShareText = rawText;
  paintDiglotCallout(diglotCallout, inspectedShare, rawText, findPairById);
}

function populateChapterOptions(chapterSelect, chapterField, chapters) {
  if (chapters.length > 1 && chapterSelect && chapterField) {
    chapterSelect.innerHTML = buildChapterOptionsHtml(chapters);
    chapterField.hidden = false;
  } else if (chapterField) {
    chapterField.hidden = true;
  }
}

function wireDragAndDrop(dropzone, formHost, onFile) {
  const toggleDrag = (over) => dropzone.classList.toggle('is-dragover', over);
  for (const target of [dropzone, formHost].filter(Boolean)) {
    target.addEventListener('dragover', (event) => {
      event.preventDefault();
      toggleDrag(true);
    });
    target.addEventListener('dragleave', (event) => {
      if (!target.contains(event.relatedTarget)) toggleDrag(false);
    });
    target.addEventListener('drop', (event) => {
      event.preventDefault();
      if (target === dropzone) event.stopPropagation();
      toggleDrag(false);
      const dropped = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
      if (dropped) onFile(dropped);
    });
  }
}

function ensureChapterDescribedBy(chapterSelect, chapterPreview) {
  if (!chapterSelect || !chapterPreview?.id || typeof chapterSelect.getAttribute !== 'function' || typeof chapterSelect.setAttribute !== 'function') {
    return;
  }
  const existing = String(chapterSelect.getAttribute('aria-describedby') || '').trim();
  const tokens = existing ? existing.split(/\s+/).filter(Boolean) : [];
  if (!tokens.includes(chapterPreview.id)) {
    tokens.push(chapterPreview.id);
    chapterSelect.setAttribute('aria-describedby', tokens.join(' '));
  }
}

function setElementAriaInvalid(el, invalid) {
  if (!el) return;
  if (invalid) {
    if (typeof el.setAttribute === 'function') el.setAttribute('aria-invalid', 'true');
  } else if (typeof el.removeAttribute === 'function') {
    el.removeAttribute('aria-invalid');
  }
}

function applyChapterValidity(model, els) {
  const { dropzone, chapterSelect, chapterPreview } = els;
  if (model.isBlocked) {
    setElementAriaInvalid(chapterSelect, model.isMultiChapter);
    setElementAriaInvalid(dropzone, !model.isMultiChapter);
    ensureChapterDescribedBy(chapterSelect, chapterPreview);
    if (!model.isMultiChapter) ensureChapterDescribedBy(dropzone, chapterPreview);
    return;
  }
  setElementAriaInvalid(chapterSelect, false);
  setElementAriaInvalid(dropzone, false);
  ensureChapterDescribedBy(chapterSelect, chapterPreview);
}

function selectChapterFromState(state, idx, els, resetSubmitButton) {
  const model = buildChapterSelectionModel(state.extractedDoc, idx);
  if (!model) return;
  state.selectedChapterText = model.selectedText;
  state.chapterTooLong = model.tooLong;
  state.chapterTooShort = model.tooShort;
  if (els.titleInput) els.titleInput.value = model.title;
  if (els.chapterPreview) {
    els.chapterPreview.hidden = false;
    if (model.isBlocked) els.chapterPreview.innerHTML = model.previewHtml;
    else els.chapterPreview.textContent = model.previewText;
  }
  applyChapterValidity(model, els);
  if (model.announcement) {
    announce(model.announcement, { politeness: 'assertive' });
  }
  resetSubmitButton();
}

function resetExtractionState(state, els, chosen, { applyImportMode, switchImportMode, resetSubmitButton }) {
  if (typeof switchImportMode === 'function') {
    switchImportMode('file');
  } else {
    applyImportMode?.('file');
  }
  clearFieldError(els.dropzone, els.fileError);
  clearFieldError(els.chapterSelect, els.fileError);
  ensureChapterDescribedBy(els.chapterSelect, els.chapterPreview);
  if (els.chapterPreview) {
    els.chapterPreview.hidden = true;
    els.chapterPreview.textContent = '';
  }
  state.extractedDoc = null;
  state.selectedChapterText = '';
  state.chapterTooShort = false;
  state.chapterTooLong = false;
  state.inspectedShare = null;
  state.inspectedShareText = '';
  resetSubmitButton();
  if (els.chapterField) els.chapterField.hidden = true;
  clearDiglotCallout(els.diglotCallout);
  if (els.fileStatus) {
    els.fileStatus.setAttribute?.('aria-live', 'polite');
    els.fileStatus.innerHTML = `<span class="spinner" aria-hidden="true"></span> reading ${escapeHtml(chosen.name)}…`;
  }
}

function startExtractionRequest(state) {
  if (state.abortController) {
    try { state.abortController.abort(); } catch {}
    state.abortController = null;
  }
  const seq = ++state.fileSeq;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  state.abortController = controller;
  return { controller, isCurrent: () => state.fileSeq === seq };
}

function looksLikeDiglotDocument(data, rawText) {
  if (data.is_diglot) return true;
  return data.kind === 'md' && (rawText.includes('diglot/1') || /^##\s+Read\b/m.test(rawText));
}

async function applyExtractedDocument(data, chosen, state, els, { resetSubmitButton, findPairById, signal, isCurrent }) {
  state.extractedDoc = data;
  const chapters = data.chapters || [];
  if (!chapters.length) throw new Error('No readable text found in that file.');
  if (els.fileStatus) {
    els.fileStatus.textContent = buildFileStatusText(chosen.name, chapters);
  }
  populateChapterOptions(els.chapterSelect, els.chapterField, chapters);
  selectChapterFromState(state, 0, els, resetSubmitButton);
  const rawText = chapters[0].text || '';
  if (els.diglotCallout && looksLikeDiglotDocument(data, rawText)) {
    await renderDiglotCallout(els.diglotCallout, rawText, state, findPairById, { signal, isCurrent });
  }
}

function handleFileExtractionError(err, els, isCurrent) {
  if (err?.name === 'AbortError' || !isCurrent()) return;
  logWarn('import-file', 'Failed to extract local file', err);
  if (els.fileStatus) {
    els.fileStatus.setAttribute?.('aria-live', 'off');
    els.fileStatus.innerHTML = `<span style="color:var(--bad)">${escapeHtml(err.message)}</span>`;
  }
  toast(err.message, 'err');
}

async function extractLocalFile(chosen, state, els, { applyImportMode, switchImportMode, resetSubmitButton, findPairById }) {
  if (!chosen) return;
  const { controller, isCurrent } = startExtractionRequest(state);
  resetExtractionState(state, els, chosen, { applyImportMode, switchImportMode, resetSubmitButton });
  try {
    const content_base64 = arrayBufferToBase64(await chosen.arrayBuffer());
    if (!isCurrent()) return;
    const data = await api('/api/import/extract', {
      method: 'POST',
      ...(controller ? { signal: controller.signal } : {}),
      body: { filename: chosen.name, content_base64 },
    });
    if (!isCurrent()) return;
    await applyExtractedDocument(data, chosen, state, els, {
      resetSubmitButton,
      findPairById,
      signal: controller?.signal || null,
      isCurrent,
    });
  } catch (err) {
    handleFileExtractionError(err, els, isCurrent);
  } finally {
    if (state.abortController === controller) state.abortController = null;
  }
}

function wireDropzoneControls(els, onFile) {
  if (!els.dropzone || !els.fileInput) return;
  els.dropzone.addEventListener('click', () => els.fileInput.click());
  els.dropzone.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      els.fileInput.click();
    }
  });
  els.fileInput.addEventListener('change', () => {
    const chosen = els.fileInput.files && els.fileInput.files[0];
    if (chosen) onFile(chosen);
  });
  wireDragAndDrop(els.dropzone, els.form, onFile);
}

export function createFileImportController({ applyImportMode, switchImportMode = null, resetSubmitButton, findPairById }) {
  const els = {
    dropzone: $('#import-dropzone'),
    fileInput: $('#import-file-input'),
    fileStatus: $('#import-file-status'),
    fileError: $('#import-file-error'),
    chapterField: $('#import-chapter-field'),
    chapterSelect: $('#import-chapter'),
    chapterPreview: $('#import-chapter-preview'),
    diglotCallout: $('#import-diglot-callout'),
    titleInput: $('#import-title'),
    form: $('#import-form'),
  };
  const state = {
    extractedDoc: null,
    selectedChapterText: '',
    chapterTooShort: false,
    chapterTooLong: false,
    inspectedShare: null,
    inspectedShareText: '',
    fileSeq: 0,
    abortController: null,
  };
  const onFile = (chosen) => extractLocalFile(chosen, state, els, {
    applyImportMode,
    switchImportMode,
    resetSubmitButton,
    findPairById,
  });

  if (els.chapterSelect) {
    els.chapterSelect.addEventListener('change', () => {
      clearFieldError(els.chapterSelect, els.fileError);
      selectChapterFromState(state, Number(els.chapterSelect.value) || 0, els, resetSubmitButton);
    });
  }
  wireDropzoneControls(els, onFile);

  return {
    dropzone: els.dropzone,
    getSelectedText: () => state.selectedChapterText,
    isChapterTooShort: () => state.chapterTooShort,
    isChapterTooLong: () => state.chapterTooLong,
    refreshPairState: () => {
      if (state.inspectedShare && state.inspectedShareText && els.diglotCallout) {
        paintDiglotCallout(els.diglotCallout, state.inspectedShare, state.inspectedShareText, findPairById, { silent: true });
      }
    },
  };
}
