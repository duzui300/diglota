import { $, $$, announce, escapeHtml } from '../lib/dom.js';
import { mdBlock, resolveReadingAidKind } from '../lib/markdown.js';
import { toast } from '../lib/toast.js';
import { isAriaDisabled, setAriaDisabled } from '../lib/busy-action.js';
import { api } from '../lib/api.js';
import { localEntry } from '../lib/glossary-cache.js';
import { emitWordSaved } from '../lib/events.js';
import { refreshDuePill } from '../lib/state.js';
import { speak } from '../lib/speech.js';
import { baseTextAttrs, readingTextAttrs, setTargetLang, targetTextAttrs } from '../lib/language.js';
import { bindOverlayFocus, restoreFocus, saveFocus } from '../lib/focus.js';
import { createFrameScheduler, streamSse } from '../lib/sse.js';

export { createFrameScheduler };

let popoverAnchor = null;
let popoverPreviousFocus = null;
let dismissedAnchorOnMousedown = null;
let lookupController = null;
let activeStreamScheduler = null;
const pendingSaveTerms = new Set();

function abortActiveStream() {
  if (activeStreamScheduler) { activeStreamScheduler.cancel(); activeStreamScheduler = null; }
  if (!lookupController) return;
  try { lookupController.abort(); } catch {}
  lookupController = null;
}

function startStreamController() {
  abortActiveStream();
  lookupController = typeof AbortController !== 'undefined' ? new AbortController() : null;
  return lookupController;
}

function rectOfAnchor(anchor) {
  if (!anchor) return null;
  if (typeof anchor.getBoundingClientRect === 'function') return anchor.getBoundingClientRect();
  return (typeof anchor.left === 'number' && typeof anchor.top === 'number') ? anchor : null;
}

export function currentHeaderHeight() {
  if (typeof document === 'undefined') return 64;
  const isReading = Boolean(document.body?.classList?.contains('is-reading'));
  const headerEl = isReading ? $('#reader-bar') : $('.topbar');
  if (!headerEl) return isReading ? 0 : 64;
  if (headerEl.hidden) return 0;
  const rect = headerEl.getBoundingClientRect();
  const rawHeight = rect.height || (isReading ? 52 : 64);
  if (
    typeof window !== 'undefined'
    && typeof window.getComputedStyle === 'function'
    && window.getComputedStyle(headerEl).position === 'static'
    && typeof rect.bottom === 'number'
  ) {
    return Math.max(0, Math.min(rawHeight, rect.bottom));
  }
  return rawHeight;
}

export function placePopover(elOrAnchor, maybeAnchor) {
  const pop = maybeAnchor !== undefined ? elOrAnchor : $('#popover');
  const anchor = maybeAnchor !== undefined ? maybeAnchor : elOrAnchor;
  if (!pop || !anchor) return;
  const rect = rectOfAnchor(anchor);
  if (!rect) return;

  const width = pop.offsetWidth || 344;
  const height = pop.offsetHeight || 220;
  const topbarH = currentHeaderHeight();
  const minLeft = window.scrollX + 12;
  const maxLeft = Math.max(minLeft, window.scrollX + window.innerWidth - width - 12);
  const left = Math.max(minLeft, Math.min(rect.left + window.scrollX - 12, maxLeft));

  let top = rect.bottom + window.scrollY + 8;
  if (rect.bottom + height + 16 > window.innerHeight && rect.top - height - 8 > topbarH + 10) {
    top = rect.top + window.scrollY - height - 8;
  }
  const minTop = window.scrollY + topbarH + 10;
  const maxTop = Math.max(minTop, window.scrollY + window.innerHeight - height - 12);
  top = Math.max(minTop, Math.min(top, maxTop));

  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

function focusPopover(pop) {
  if (!pop || typeof pop.focus !== 'function') return;
  try { pop.focus({ preventScroll: true }); } catch { pop.focus(); }
}

function setPopoverBusy(busy) {
  const body = $('#pop-body');
  if (body) body.setAttribute('aria-busy', busy ? 'true' : 'false');
}

export function consumeDismissedPopoverAnchor(anchor) {
  if (!anchor || dismissedAnchorOnMousedown !== anchor) return false;
  dismissedAnchorOnMousedown = null;
  return true;
}

export function closePopover({ restore = true } = {}) {
  const pop = $('#popover');
  const wasOpen = Boolean(pop && !pop.hidden);
  const anchor = popoverAnchor;
  const prev = popoverPreviousFocus;
  if (pop) pop.hidden = true;
  setPopoverBusy(false);
  abortActiveStream();
  popoverAnchor = null;
  popoverPreviousFocus = null;
  dismissedAnchorOnMousedown = null;
  if (wasOpen && restore) {
    restoreFocus(anchor && typeof anchor.focus === 'function' ? anchor : prev);
  }
}

export function initPopoverListeners() {
  const popEl = $('#popover');
  if (popEl) {
    bindOverlayFocus(popEl);
  }
  $('#pop-close')?.addEventListener('click', () => closePopover());
  // Capture-phase mousedown closes before a click on another word reopens.
  document.addEventListener('mousedown', (event) => {
    const pop = $('#popover');
    if (!pop || pop.hidden) {
      dismissedAnchorOnMousedown = null;
      return;
    }
    const target = event.target;
    if (target.closest && (target.closest('#popover') || target.closest('#selection-bar'))) return;
    const activeAnchor = popoverAnchor;
    const clickedSameAnchor = Boolean(
      activeAnchor
      && target
      && (
        target === activeAnchor
        || (typeof activeAnchor.contains === 'function' && activeAnchor.contains(target))
        || (typeof target.closest === 'function' && target.closest('.w') === activeAnchor)
      ),
    );
    closePopover({ restore: false });
    if (clickedSameAnchor) {
      dismissedAnchorOnMousedown = activeAnchor;
    }
  }, true);

  window.addEventListener('resize', () => {
    const pop = $('#popover');
    if (pop && !pop.hidden && popoverAnchor) placePopover(pop, popoverAnchor);
  });
}

export function showLookupPanel(term, anchor, statusMessage = 'Asking the tutor…') {
  abortActiveStream();
  const pop = $('#popover');
  if (pop && pop.hidden) popoverPreviousFocus = saveFocus();
  popoverAnchor = anchor;
  const popTerm = $('#pop-term');
  popTerm.removeAttribute('lang');
  popTerm.removeAttribute('dir');
  popTerm.textContent = term.length > 60 ? `${term.slice(0, 60)}…` : term;
  $('#pop-sub').textContent = 'working…';
  $('#pop-body').innerHTML = '<div class="loading"><span class="spinner" aria-hidden="true"></span> asking the tutor</div>';
  setPopoverBusy(true);
  $('#pop-actions').innerHTML = '';
  pop.hidden = false;
  placePopover(pop, anchor);
  focusPopover(pop);
  if (statusMessage) announce(statusMessage);
}

export function setLookupPanel(term, sub, bodyHtml) {
  $('#pop-term').textContent = term.length > 60 ? `${term.slice(0, 60)}…` : term;
  $('#pop-sub').textContent = sub;
  $('#pop-body').innerHTML = bodyHtml;
  setPopoverBusy(false);
  const pop = $('#popover');
  if (pop && !pop.hidden && popoverAnchor) placePopover(pop, popoverAnchor);
}

function renderLookupFailure(pop, anchor, { message, detail, retryable, onRetry }) {
  setPopoverBusy(false);
  $('#pop-sub').textContent = '';
  const detailHtml = detail
    ? `<div class="muted small" style="margin-top:4px;opacity:.8">${escapeHtml(detail)}</div>`
    : '';
  $('#pop-body').innerHTML = `<div class="muted small">${escapeHtml(message)}</div>${detailHtml}`;
  if (retryable) {
    $('#pop-actions').innerHTML = '<button type="button" class="btn sm ghost" id="pop-retry">Retry</button>';
    $('#pop-retry')?.addEventListener('click', onRetry);
  }
  placePopover(pop, anchor);
  announce(`Lookup failed: ${message}`, { politeness: 'assertive' });
}

function openLookupLoading(word, anchor, deep, pair = null) {
  const pop = $('#popover');
  if (pop && pop.hidden) popoverPreviousFocus = saveFocus();
  popoverAnchor = anchor;
  const popTerm = $('#pop-term');
  popTerm.textContent = word;
  setTargetLang(popTerm, pair || undefined);
  $('#pop-sub').textContent = deep ? 'asking the tutor…' : 'looking up…';
  $('#pop-body').innerHTML = `<div class="loading"><span class="spinner" aria-hidden="true"></span>
    ${deep ? 'asking the tutor for the full entry' : 'looking up'}</div>`;
  setPopoverBusy(true);
  $('#pop-actions').innerHTML = '';
  pop.hidden = false;
  placePopover(pop, anchor);
  focusPopover(pop);
  announce(deep ? `Asking the tutor for ${word}…` : `Looking up ${word}…`);
  return pop;
}

export async function lookupWord(word, sentence, slug, anchor, savedTerm, options = {}) {
  const deep = options.deep === true;
  const fresh = options.fresh === true;
  const onSaved = typeof options.onSaved === 'function' ? options.onSaved : null;
  const pair = options.pair || null;
  const contextRuns = Array.isArray(options.contextRuns) && options.contextRuns.length ? options.contextRuns : null;
  const controller = startStreamController();
  const pop = openLookupLoading(word, anchor, deep, pair);

  const local = (deep || fresh)
    ? null
    : localEntry(word, slug, pair ? { pair } : null);
  if (local) {
    paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: true, onSaved, pair, contextRuns });
    placePopover(pop, anchor);
  }

  const retry = () => lookupWord(word, sentence, slug, anchor, savedTerm, { deep, fresh: true, onSaved, pair, contextRuns });
  const ctx = { word, sentence, slug, anchor, savedTerm, provisional: false, onSaved, pair, contextRuns };
  const lookupBody = { term: word, sentence: sentence || '', slug: slug || null, deep, fresh };
  if (pair?.id) lookupBody.pair = pair.id;
  let data;
  try {
    data = await api('/api/word/lookup', {
      method: 'POST',
      body: lookupBody,
      ...(controller ? { signal: controller.signal } : {}),
    });
  } catch (err) {
    if (err?.name === 'AbortError' || popoverAnchor !== anchor) return;
    if (local) { paintEntry(local, ctx); return; }
    renderLookupFailure(pop, anchor, { message: err.message, retryable: true, onRetry: retry });
    return;
  }
  if (popoverAnchor !== anchor) return;
  if (data.error) {
    if (local) { paintEntry(local, ctx); return; }
    renderLookupFailure(pop, anchor, { message: data.error, detail: data.detail, retryable: Boolean(data.retryable), onRetry: retry });
    return;
  }
  paintEntry(data, ctx);
}

function pendingKey(raw, pair = null) {
  const key = raw ? String(raw).toLowerCase() : '';
  if (!key) return '';
  return pair?.id ? `${pair.id}:${key}` : key;
}

function addSavedKeys(savedTerm, candidates) {
  const added = [];
  if (!savedTerm || typeof savedTerm.add !== 'function') return added;
  for (const raw of candidates) {
    const key = raw ? String(raw).toLowerCase() : '';
    if (key && !savedTerm.has(key)) {
      savedTerm.add(key);
      added.push(key);
    }
  }
  return added;
}

function addPendingSaveKeys(candidates, pair = null) {
  const added = [];
  for (const raw of candidates) {
    const key = pendingKey(raw, pair);
    if (key && !pendingSaveTerms.has(key)) {
      pendingSaveTerms.add(key);
      added.push(key);
    }
  }
  return added;
}

function isSavePending(data, word, pair = null) {
  if (!pendingSaveTerms.size) return false;
  const candidates = [data.lemma, data.display || data.term || word, word];
  return candidates.some((raw) => {
    const key = pendingKey(raw, pair);
    return Boolean(key && pendingSaveTerms.has(key));
  });
}

function notifyWordSaved(payload, onSaved) {
  if (onSaved) {
    onSaved(payload);
  } else {
    $$('.w').forEach((el) => {
      if (el.dataset.word?.toLowerCase() === String(payload.term).toLowerCase()) el.classList.add('saved');
    });
  }
  emitWordSaved(payload);
}

function buildSavePayload(data, { termToSave, lemmaToSave, slug, sentence, contextRuns = null }) {
  return {
    term: termToSave, lemma: lemmaToSave, gloss: data.gloss || null, pos: data.pos || null,
    note: [data.sense, data.note].filter(Boolean).join('. ') || null,
    reading: data.reading || null, hanja: data.hanja || null, ipa: data.ipa || null,
    pronunciation_note: data.pronunciation_note || null, article_slug: slug, context: sentence,
    context_runs: Array.isArray(contextRuns) && contextRuns.length ? contextRuns : null,
  };
}

function wireSaveButton(data, { word, sentence, slug, anchor, savedTerm, onSaved, pair = null, contextRuns = null, already = false }) {
  const saveBtn = $('#pop-save');
  if (!saveBtn || already) return;
  saveBtn.addEventListener('click', async () => {
    if (isAriaDisabled(saveBtn) || isAlreadySaved(savedTerm, data, word) || isSavePending(data, word, pair)) return;
    setAriaDisabled(saveBtn, true, { busy: true });
    saveBtn.textContent = 'Saving…';
    const termToSave = data.display || data.term || word;
    const lemmaToSave = data.lemma || data.term || word.toLowerCase();
    const pendingKeys = addPendingSaveKeys([lemmaToSave, termToSave, word], pair);
    try {
      const result = await api('/api/word/save', {
        method: 'POST',
        body: buildSavePayload(data, { termToSave, lemmaToSave, slug, sentence, contextRuns }),
      });
      for (const key of pendingKeys) pendingSaveTerms.delete(key);
      addSavedKeys(savedTerm, [lemmaToSave, termToSave, word]);
      if (!popoverAnchor || popoverAnchor === anchor) {
        const activeBtn = $('#pop-save') || saveBtn;
        setAriaDisabled(activeBtn, true, { busy: false });
        activeBtn.textContent = 'Saved';
        activeBtn.classList.remove('primary');
      }
      notifyWordSaved({ term: termToSave, lemma: lemmaToSave, word, stage: 'new', entry: data }, onSaved);
      toast(`Saved “${data.lemma || word}”. Your deck now holds ${result.total} ${result.total === 1 ? 'word' : 'words'}.`);
      refreshDuePill();
    } catch (err) {
      for (const key of pendingKeys) pendingSaveTerms.delete(key);
      if (!popoverAnchor || popoverAnchor === anchor) {
        const activeBtn = $('#pop-save') || saveBtn;
        setAriaDisabled(activeBtn, false, { busy: false });
        activeBtn.textContent = 'Save word';
        activeBtn.classList.add('primary');
      }
      toast(err.message, 'err');
    }
  });
}

function restorePopoverFocus(pop, focusWasInPopover, activeId) {
  if (!focusWasInPopover || !pop) return;
  const current = typeof document !== 'undefined' ? document.activeElement : null;
  if (current && current !== pop && pop.contains(current) && (!activeId || current.id === activeId)) return;
  const target = activeId && typeof document !== 'undefined' ? document.getElementById(activeId) : null;
  restoreFocus(target && pop.contains(target) ? target : pop, pop);
}

function buildEntryBodyHtml(data, provisional, pair = null) {
  const p = pair || undefined;
  const langDir = targetTextAttrs(p);
  const baseAttrs = baseTextAttrs(p);
  const bits = [];
  if (data.looked_up_before > 1) {
    bits.push(`<div class="nudge">You have looked this up ${data.looked_up_before} times.
      It is probably worth saving.</div>`);
  }
  const readingKind = data.reading ? resolveReadingAidKind(data.reading, p) : '';
  const aidBits = [
    data.reading ? `<span class="popover-aid popover-reading aid-${escapeHtml(readingKind)}" ${readingTextAttrs(data.reading, p)}>${escapeHtml(data.reading)}</span>` : '',
    data.hanja ? `<span class="popover-aid popover-hanja aid-hanja" lang="zh-Hant">${escapeHtml(data.hanja)}</span>` : '',
    data.ipa ? `<span class="popover-aid popover-ipa aid-ipa">${escapeHtml(data.ipa)}</span>` : '',
  ].filter(Boolean);
  if (aidBits.length) bits.push(`<div class="popover-aids">${aidBits.join('')}</div>`);
  if (data.pronunciation_note) bits.push(`<div class="popover-pron-note" ${baseAttrs}>${escapeHtml(data.pronunciation_note)}</div>`);
  if (data.gloss) bits.push(`<div class="gloss-big" ${baseAttrs}>${escapeHtml(data.gloss)}</div>`);
  if (data.sense) bits.push(`<div class="small muted" ${baseAttrs}>${escapeHtml(data.sense)}</div>`);
  if (data.note) bits.push(`<div style="margin-top:8px" ${baseAttrs}>${escapeHtml(data.note)}</div>`);
  if (data.example) {
    bits.push(`<div class="popover-example-block" style="margin-top:10px">
      <div class="popover-example-row">
        <div class="ex" ${langDir}>${escapeHtml(data.example)}</div>
        <button type="button" class="btn ghost xs pop-ex-hear" id="pop-ex-say" aria-label="Hear example sentence" title="Hear example sentence">Hear</button>
      </div>
      <div class="ex-en" ${baseAttrs}>${escapeHtml(data.example_en || '')}</div></div>`);
  }
  if (data.related && data.related.length) {
    bits.push(`<div style="margin-top:9px" class="small muted">also: ${data.related.map((term) => `<span ${langDir}>${escapeHtml(term)}</span>`).join(', ')}</div>`);
  }
  if (provisional) {
    bits.push('<div class="loading" style="margin-top:8px"><span class="spinner" aria-hidden="true"></span> full entry</div>');
  }
  return bits.join('') || '<div class="muted small">No entry.</div>';
}

function isAlreadySaved(savedTerm, data, word) {
  if (!savedTerm) return false;
  const lemmaKey = String(data.lemma || '').toLowerCase();
  const displayKey = String(data.display || data.term || word || '').toLowerCase();
  const wordKey = word ? String(word).toLowerCase() : '';
  return Boolean((lemmaKey && savedTerm.has(lemmaKey))
    || (displayKey && savedTerm.has(displayKey))
    || (wordKey && savedTerm.has(wordKey)));
}

function formatEntrySource(source) {
  if (!source) return '';
  if (source === 'your deck') return 'from your deck';
  return source === 'focus' ? 'from this lesson' : `from ${source}`;
}

function renderEntryActions(data, { word, sentence, slug, anchor, savedTerm, provisional, onSaved, pair = null, contextRuns = null }) {
  const already = isAlreadySaved(savedTerm, data, word);
  const saving = !already && isSavePending(data, word, pair);
  const disabled = already || saving;
  const label = already ? 'Saved' : (saving ? 'Saving…' : 'Save word');
  const saveBtnHtml = `<button type="button" class="btn sm ${already ? '' : 'primary'}" id="pop-save"${disabled ? ' aria-disabled="true"' : ''}${saving ? ' aria-busy="true"' : ''}>${label}</button>`;
  const speakOpts = pair ? { role: 'target', pair } : 'target';
  if (provisional) {
    $('#pop-actions').innerHTML = `${saveBtnHtml}<button type="button" class="btn sm ghost" id="pop-say">Hear it</button>`;
    $('#pop-say').addEventListener('click', () => speak(data.display || word, speakOpts));
    wireSaveButton(data, { word, sentence, slug, anchor, savedTerm, onSaved, pair, contextRuns, already });
    return;
  }
  const fromCorpus = !data.model && !data.error;
  $('#pop-actions').innerHTML = `${saveBtnHtml}
    <button type="button" class="btn sm ghost" id="pop-say">Hear it</button>
    ${fromCorpus ? '<button type="button" class="btn sm ghost" id="pop-deep" title="Ask the tutor for the lemma, an example and a note">Full entry</button>' : ''}
    <button type="button" class="btn sm ghost" id="pop-explain">Explain</button>`;
  $('#pop-deep')?.addEventListener('click', () =>
    lookupWord(word, sentence, slug, anchor, savedTerm, { deep: true, onSaved, pair, contextRuns }));
  $('#pop-explain').addEventListener('click', () => explainPassage(data.display || word, sentence, anchor, { slug, pair }));
  $('#pop-say').addEventListener('click', () => speak(data.display || word, speakOpts));
  wireSaveButton(data, { word, sentence, slug, anchor, savedTerm, onSaved, pair, contextRuns, already });
}

export function paintEntry(data, ctx) {
  const { word, anchor, provisional, pair = null } = ctx;
  const pop = $('#popover');
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const focusWasInPopover = Boolean(pop && activeEl && (activeEl === pop || pop.contains(activeEl)));
  const activeId = focusWasInPopover && activeEl?.id ? activeEl.id : '';

  const popTerm = $('#pop-term');
  popTerm.textContent = data.lemma || word;
  setTargetLang(popTerm, pair || undefined);
  $('#pop-sub').textContent = [
    data.pos,
    data.display && data.display !== data.lemma ? `as “${data.display}”` : '',
    formatEntrySource(data.source),
  ].filter(Boolean).join(', ');

  $('#pop-body').innerHTML = buildEntryBodyHtml(data, provisional, pair);
  setPopoverBusy(Boolean(provisional));
  if ($('#pop-ex-say') && data.example) {
    const speakOpts = pair ? { role: 'target', pair } : 'target';
    $('#pop-ex-say').addEventListener('click', () => speak(data.example, speakOpts));
  }

  renderEntryActions(data, ctx);
  placePopover(pop, anchor);
  restorePopoverFocus(pop, focusWasInPopover, activeId);
  if (!provisional) {
    announce(data.gloss ? `${data.lemma || word}: ${data.gloss}` : `Lookup ready for ${data.lemma || word}`);
  }
}

export async function runPopoverStream({ url, body, anchor, onFrame, onFinish, onFail }) {
  const controller = startStreamController();
  let acc = '';
  const scheduler = createFrameScheduler(() => {
    if (popoverAnchor !== anchor) return;
    onFrame(acc);
    placePopover($('#popover'), anchor);
  });
  activeStreamScheduler = scheduler;
  try {
    await streamSse(url, body, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        scheduler.schedule();
      },
      onDone(payload) {
        scheduler.cancel();
        if (popoverAnchor !== anchor) return;
        onFinish(payload, acc);
      },
    });
  } catch (err) {
    scheduler.cancel();
    if (err?.name === 'AbortError' || popoverAnchor !== anchor) return;
    onFail(err);
  } finally {
    scheduler.cancel();
    if (activeStreamScheduler === scheduler) activeStreamScheduler = null;
  }
}

export async function explainPassage(text, sentence, anchor, options = {}) {
  const body = $('#pop-body');
  if (!body) return;
  const slug = options?.slug || null;
  const pairId = typeof options?.pair === 'string'
    ? options.pair
    : (options?.pair?.id || null);
  $('#pop-explain-out', body)?.remove();
  setPopoverBusy(true);
  announce('Working out the grammar…');
  const mdPair = options?.pair || null;
  const explainAttrs = baseTextAttrs(mdPair && typeof mdPair === 'object' ? mdPair : undefined);
  body.insertAdjacentHTML('beforeend',
    `<div class="explanation" id="pop-explain-out" ${explainAttrs}><div class="loading"><span class="spinner" aria-hidden="true"></span> working out the grammar</div></div>`);
  placePopover($('#popover'), anchor);

  const reqBody = { text, sentence, question: null };
  if (slug) reqBody.slug = slug;
  if (pairId) reqBody.pair = pairId;
  await runPopoverStream({
    url: '/api/explain/stream',
    body: reqBody,
    anchor,
    onFrame(acc) { const out = $('#pop-explain-out'); if (out) out.innerHTML = mdBlock(acc, mdPair); },
    onFinish(payload, acc) {
      const finalText = (payload && typeof payload.explanation === 'string' && payload.explanation) || acc;
      const out = $('#pop-explain-out');
      if (out) out.innerHTML = mdBlock(finalText, mdPair);
      setPopoverBusy(false);
      placePopover($('#popover'), anchor);
      announce('Grammar explanation ready.');
    },
    onFail(err) {
      setPopoverBusy(false);
      const out = $('#pop-explain-out');
      if (out) out.outerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
      placePopover($('#popover'), anchor);
      announce(`Explanation failed: ${err.message}`, { politeness: 'assertive' });
    },
  });
}
