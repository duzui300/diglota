import { $, announce, clearFieldError, escapeHtml, toast } from '../lib/dom.js';
import { api } from '../lib/api.js';
import { emitLibraryChanged } from '../lib/events.js';
import { switchLanguagePair } from '../lib/state.js';
import { getLanguagePair, pairLabel } from '../lib/language.js';
import { closeModal } from '../components/overlays.js';

export const MIN_SOURCE_WORDS = 120;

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
  const orig = btn.textContent;
  const containerButtons = btn?.closest?.('.diglot-offline-banner')?.querySelectorAll?.('button');
  const buttons = Array.from(new Set([
    ...(Array.isArray(siblingButtons) ? siblingButtons : []),
    ...(containerButtons ? Array.from(containerButtons) : []),
    btn,
    $('#import-diglot-switch'),
    $('#import-diglot-direct'),
  ].filter(Boolean)));
  for (const item of buttons) item.disabled = true;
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
    for (const item of buttons) item.disabled = false;
    btn.textContent = orig;
    toast(err.message, 'err');
  }
}

async function renderDiglotCallout(diglotCallout, rawText, findPairById, { signal = null, isCurrent = () => true } = {}) {
  let inspectedShare = null;
  try {
    inspectedShare = await api('/api/transfer/inspect', {
      method: 'POST',
      ...(signal ? { signal } : {}),
      body: { text: rawText },
    });
  } catch (err) {
    if (err?.name === 'AbortError' || !isCurrent()) return;
    inspectedShare = null;
  }
  if (!isCurrent()) return;
  const lessonPairId = inspectedShare?.ok ? inspectedShare.language_pair : null;
  const lessonPair = lessonPairId ? findPairById(lessonPairId) : null;
  const isCrossPair = Boolean(lessonPairId && lessonPairId !== getLanguagePair().id);
  const lessonPairName = lessonPair ? pairLabel(lessonPair) : (lessonPairId || '');

  diglotCallout.hidden = false;
  diglotCallout.innerHTML = `
    <div class="diglot-offline-banner">
      <div>
        <strong>Ready-made lesson detected${lessonPairName ? ` (${escapeHtml(lessonPairName)})` : ''}.</strong>
        <span class="small muted">${isCrossPair
          ? `This lesson uses ${escapeHtml(lessonPairName)}. Import and switch pairs so it appears in your library right away.`
          : 'Import directly into your library with no AI model needed.'}</span>
      </div>
      <div class="row" style="gap:6px">
        ${isCrossPair
          ? `<button type="button" class="btn primary sm" id="import-diglot-switch">Import &amp; switch to ${escapeHtml(lessonPairName)}</button>
             <button type="button" class="btn sm" id="import-diglot-direct">Import only</button>`
          : '<button type="button" class="btn primary sm" id="import-diglot-direct">Import offline</button>'}
      </div>
    </div>`;

  const calloutSummary = isCrossPair
    ? `Ready-made lesson detected${lessonPairName ? ` (${lessonPairName})` : ''}. This lesson uses ${lessonPairName}. Import and switch pairs so it appears in your library right away.`
    : `Ready-made lesson detected${lessonPairName ? ` (${lessonPairName})` : ''}. Import directly into your library with no AI model needed.`;
  announce(calloutSummary, { politeness: 'polite' });

  const switchBtn = $('#import-diglot-switch', diglotCallout);
  if (switchBtn) {
    switchBtn.addEventListener('click', () =>
      doOfflineDiglotImport(switchBtn, rawText, { switchPair: true, lessonPairId }));
  }
  const directBtn = $('#import-diglot-direct', diglotCallout);
  if (directBtn) {
    directBtn.addEventListener('click', () =>
      doOfflineDiglotImport(directBtn, rawText, { switchPair: false, lessonPairId }));
  }
}

function populateChapterOptions(chapterSelect, chapterField, chapters) {
  if (chapters.length > 1 && chapterSelect && chapterField) {
    chapterSelect.innerHTML = chapters.map((ch, i) => {
      const w = Number(ch.words || 0);
      const shortTag = w < MIN_SOURCE_WORDS ? ' — too short' : '';
      return `<option value="${i}">Chapter ${i + 1}: ${escapeHtml(ch.title)} (${w.toLocaleString()} words${shortTag})</option>`;
    }).join('');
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

function selectChapterFromState(state, idx, { chapterSelect, chapterPreview, resetSubmitButton }) {
  const chapters = state.extractedDoc?.chapters;
  if (!chapters || !chapters.length) return;
  const chapter = chapters[idx] || chapters[0];
  state.selectedChapterText = chapter.text || '';
  const words = Number(chapter.words || 0);
  state.chapterTooShort = words < MIN_SOURCE_WORDS;
  const titleInput = $('#import-title');
  if (titleInput) {
    titleInput.value = chapters.length > 1
      ? `${state.extractedDoc.title}: ${chapter.title}`
      : (chapter.title || state.extractedDoc.title || '');
  }
  if (state.chapterTooShort) {
    const warningText = `Too short to weave (${words.toLocaleString()} words — minimum ${MIN_SOURCE_WORDS} words required). Pick another chapter.`;
    if (chapterPreview) {
      chapterPreview.hidden = false;
      chapterPreview.innerHTML = `<span class="import-chapter-warn">${escapeHtml(warningText)}</span>`;
    }
    if (chapterSelect && typeof chapterSelect.setAttribute === 'function') {
      chapterSelect.setAttribute('aria-invalid', 'true');
    }
    ensureChapterDescribedBy(chapterSelect, chapterPreview);
  } else {
    if (chapterSelect && typeof chapterSelect.removeAttribute === 'function') {
      chapterSelect.removeAttribute('aria-invalid');
    }
    ensureChapterDescribedBy(chapterSelect, chapterPreview);
    if (chapterPreview) {
      chapterPreview.hidden = false;
      chapterPreview.textContent = chapter.preview
        ? `${words.toLocaleString()} words — ${chapter.preview}`
        : `${words.toLocaleString()} words`;
    }
  }
  resetSubmitButton();
}

async function extractLocalFile(chosen, state, els, { applyImportMode, resetSubmitButton, findPairById }) {
  if (!chosen) return;
  if (state.abortController) {
    try { state.abortController.abort(); } catch {}
    state.abortController = null;
  }
  const seq = ++state.fileSeq;
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  state.abortController = controller;
  const isCurrent = () => state.fileSeq === seq;

  applyImportMode('file');
  clearFieldError(els.dropzone, $('#import-file-error'));
  clearFieldError(els.chapterSelect, $('#import-file-error'));
  ensureChapterDescribedBy(els.chapterSelect, els.chapterPreview);
  if (els.chapterPreview) els.chapterPreview.textContent = '';
  state.extractedDoc = null;
  state.selectedChapterText = '';
  state.chapterTooShort = false;
  resetSubmitButton();
  if (els.chapterField) els.chapterField.hidden = true;
  if (els.diglotCallout) { els.diglotCallout.hidden = true; els.diglotCallout.innerHTML = ''; }
  if (els.fileStatus) els.fileStatus.innerHTML = `<span class="spinner" aria-hidden="true"></span> reading ${escapeHtml(chosen.name)}…`;

  try {
    const content_base64 = arrayBufferToBase64(await chosen.arrayBuffer());
    if (!isCurrent()) return;
    const data = await api('/api/import/extract', {
      method: 'POST',
      ...(controller ? { signal: controller.signal } : {}),
      body: { filename: chosen.name, content_base64 },
    });
    if (!isCurrent()) return;
    state.extractedDoc = data;
    const chapters = data.chapters || [];
    if (!chapters.length) throw new Error('No readable text found in that file.');

    const totalWords = chapters.reduce((sum, ch) => sum + Number(ch.words || 0), 0);
    if (els.fileStatus) {
      els.fileStatus.textContent = chapters.length > 1
        ? `${chosen.name} (${chapters.length} chapters, ${totalWords.toLocaleString()} words)`
        : `${chosen.name} (${totalWords.toLocaleString()} words)`;
    }
    populateChapterOptions(els.chapterSelect, els.chapterField, chapters);
    selectChapterFromState(state, 0, {
      chapterSelect: els.chapterSelect,
      chapterPreview: els.chapterPreview,
      resetSubmitButton,
    });

    const rawText = chapters[0].text || '';
    const looksDiglot = Boolean(data.is_diglot)
      || (data.kind === 'md' && (rawText.includes('diglot/1') || /^##\s+Read\b/m.test(rawText)));
    if (looksDiglot && els.diglotCallout) {
      await renderDiglotCallout(els.diglotCallout, rawText, findPairById, {
        signal: controller?.signal || null,
        isCurrent,
      });
    }
  } catch (err) {
    if (err?.name === 'AbortError' || !isCurrent()) return;
    if (els.fileStatus) els.fileStatus.innerHTML = `<span style="color:var(--bad)">${escapeHtml(err.message)}</span>`;
    announce(err.message, { politeness: 'assertive' });
    toast(err.message, 'err');
  } finally {
    if (state.abortController === controller) state.abortController = null;
  }
}

export function createFileImportController({ applyImportMode, resetSubmitButton, findPairById }) {
  const els = {
    dropzone: $('#import-dropzone'),
    fileInput: $('#import-file-input'),
    fileStatus: $('#import-file-status'),
    chapterField: $('#import-chapter-field'),
    chapterSelect: $('#import-chapter'),
    chapterPreview: $('#import-chapter-preview'),
    diglotCallout: $('#import-diglot-callout'),
  };
  const state = {
    extractedDoc: null,
    selectedChapterText: '',
    chapterTooShort: false,
    fileSeq: 0,
    abortController: null,
  };
  const onFile = (chosen) => extractLocalFile(chosen, state, els, { applyImportMode, resetSubmitButton, findPairById });

  if (els.chapterSelect) {
    els.chapterSelect.addEventListener('change', () => {
      clearFieldError(els.chapterSelect, $('#import-file-error'));
      selectChapterFromState(state, Number(els.chapterSelect.value) || 0, {
        chapterSelect: els.chapterSelect,
        chapterPreview: els.chapterPreview,
        resetSubmitButton,
      });
    });
  }
  if (els.dropzone && els.fileInput) {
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
    wireDragAndDrop(els.dropzone, $('#import-form'), onFile);
  }

  return {
    dropzone: els.dropzone,
    getSelectedText: () => state.selectedChapterText,
    isChapterTooShort: () => state.chapterTooShort,
  };
}
