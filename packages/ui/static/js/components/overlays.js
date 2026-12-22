import { $, $$, announce, escapeHtml, extractSelectionPlainText, mdBlock, toast } from '../lib/dom.js';
import { api, localEntry } from '../lib/api.js';
import { refreshDuePill } from '../lib/state.js';
import { speak } from '../lib/speech.js';
import { baseName, minWordLength, selectionTarget, setTargetLang, targetLangAttr, targetName } from '../lib/language.js';
import {
  focusFirst,
  restoreFocus,
  saveFocus,
  setBackgroundInert,
  trapTab,
} from '../lib/focus.js';

let popoverAnchor = null;
let popoverPreviousFocus = null;
let lookupController = null;
let activeStreamScheduler = null;
let selectionBarBound = false;
let overlaysInitialized = false;
let interactingWithSelectionBar = false;
let selectionBarTimer = null;
let modalPreviousFocus = null;
let cachedSelectionText = '';
let cachedSelectionRect = null;

function trapModalTab(event) {
  const modal = $('#modal');
  if (!modal || modal.hidden) return;
  const card = $('.modal-card', modal);
  if (!card) return;
  trapTab(event, card);
}

export function openModal(title, bodyHtml) {
  const modal = $('#modal');
  if (!modal) return;
  if (modal.hidden) {
    modalPreviousFocus = saveFocus();
  }
  $('#modal-title').textContent = title;
  $('#modal-body').innerHTML = bodyHtml;
  modal.hidden = false;
  setBackgroundInert(modal, true);
  const card = $('.modal-card', modal);
  if (card) focusFirst(card);
}

export function closeModal({ restore = true } = {}) {
  const modal = $('#modal');
  const wasOpen = Boolean(modal && !modal.hidden);
  if (modal) {
    modal.hidden = true;
    setBackgroundInert(modal, false);
  }
  const prev = modalPreviousFocus;
  modalPreviousFocus = null;
  if (wasOpen && restore) {
    restoreFocus(prev);
  }
}

export function createFrameScheduler(renderFn) {
  let pendingId = null;
  let usingRaf = false;

  const schedule = () => {
    if (pendingId !== null) return;
    const run = () => {
      pendingId = null;
      usingRaf = false;
      renderFn();
    };
    if (typeof requestAnimationFrame === 'function') {
      usingRaf = true;
      pendingId = requestAnimationFrame(run);
    } else {
      usingRaf = false;
      pendingId = setTimeout(run, 16);
    }
  };

  const cancel = () => {
    if (pendingId === null) return;
    const id = pendingId;
    const wasRaf = usingRaf;
    pendingId = null;
    usingRaf = false;
    if (wasRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(id);
    } else {
      clearTimeout(id);
    }
  };

  return { schedule, cancel };
}

function abortActiveStream() {
  if (activeStreamScheduler) {
    activeStreamScheduler.cancel();
    activeStreamScheduler = null;
  }
  if (!lookupController) return;
  try { lookupController.abort(); } catch {}
  lookupController = null;
}

function startStreamController() {
  abortActiveStream();
  lookupController = typeof AbortController !== 'undefined' ? new AbortController() : null;
  return lookupController;
}

function parseSseFrame(rawFrame) {
  let eventName = 'message';
  const dataLines = [];
  for (const line of rawFrame.split('\n')) {
    if (!line || line.startsWith(':')) continue;
    if (line.startsWith('event:')) {
      eventName = line.slice(6).trim() || 'message';
    } else if (line.startsWith('data:')) {
      const value = line.slice(5);
      dataLines.push(value.startsWith(' ') ? value.slice(1) : value);
    }
  }
  if (!dataLines.length) return null;
  const rawData = dataLines.join('\n');
  let payload;
  try {
    payload = JSON.parse(rawData);
  } catch {
    payload = { text: rawData };
  }
  return { event: eventName, payload };
}

export async function streamSse(url, body, { signal, onDelta, onDone, onError } = {}) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Diglota-Request': '1',
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!res.ok) {
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    const detail = (data && (data.detail || data.error)) || `HTTP ${res.status}`;
    const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
    if (onError) onError(err);
    throw err;
  }

  const contentType = (res.headers && res.headers.get && res.headers.get('content-type')) || '';
  if (!contentType.includes('text/event-stream') || !res.body || typeof res.body.getReader !== 'function') {
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { text }; }
    const fallbackText = data.explanation ?? data.translation ?? data.text ?? '';
    if (fallbackText && onDelta) onDelta(String(fallbackText), data);
    if (onDone) onDone(data);
    return data;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let donePayload = null;

  const dispatchFrame = (rawFrame) => {
    const parsed = parseSseFrame(rawFrame);
    if (!parsed) return;
    if (parsed.event === 'delta') {
      const chunk = parsed.payload && typeof parsed.payload === 'object'
        ? (parsed.payload.text ?? parsed.payload.delta ?? '')
        : String(parsed.payload ?? '');
      if (chunk && onDelta) onDelta(String(chunk), parsed.payload);
      return;
    }
    if (parsed.event === 'done') {
      donePayload = parsed.payload;
      if (onDone) onDone(parsed.payload);
      return;
    }
    if (parsed.event === 'error') {
      const msg = (parsed.payload && (parsed.payload.detail || parsed.payload.error)) || 'Stream failed';
      const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
      if (onError) onError(err);
      throw err;
    }
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
      let sep;
      while ((sep = buffer.indexOf('\n\n')) !== -1) {
        const frame = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        dispatchFrame(frame);
      }
    }
    buffer += decoder.decode().replace(/\r\n/g, '\n');
    if (buffer.trim()) dispatchFrame(buffer);
  } finally {
    try { reader.releaseLock(); } catch {}
  }

  return donePayload;
}

function rectOfAnchor(anchor) {
  if (!anchor) return null;
  if (typeof anchor.getBoundingClientRect === 'function') {
    return anchor.getBoundingClientRect();
  }
  if (typeof anchor.left === 'number' && typeof anchor.top === 'number') {
    return anchor;
  }
  return null;
}

function currentHeaderHeight() {
  if (typeof document !== 'undefined' && document.body.classList.contains('is-reading')) {
    const readerBar = $('#reader-bar');
    if (readerBar && !readerBar.hidden) return readerBar.getBoundingClientRect().height || 52;
    return 0;
  }
  const topbar = $('.topbar');
  if (!topbar) return 64;
  return topbar.getBoundingClientRect().height || 64;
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
  let left = rect.left + window.scrollX - 12;
  left = Math.max(minLeft, Math.min(left, maxLeft));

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
  try {
    pop.focus({ preventScroll: true });
  } catch {
    pop.focus();
  }
}

function setPopoverBusy(busy) {
  const body = $('#pop-body');
  if (body) body.setAttribute('aria-busy', busy ? 'true' : 'false');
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
  if (wasOpen && restore) {
    const target = anchor && typeof anchor.focus === 'function' ? anchor : prev;
    restoreFocus(target);
  }
}

export function initOverlays() {
  if (overlaysInitialized || typeof document === 'undefined') return;
  overlaysInitialized = true;

  $('#modal-close')?.addEventListener('click', closeModal);
  $('#modal')?.addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
  $('#modal')?.addEventListener('keydown', trapModalTab);
  $('#pop-close')?.addEventListener('click', () => closePopover());

  // Capture-phase mousedown closes before a click on another word reopens.
  document.addEventListener('mousedown', (event) => {
    const pop = $('#popover');
    if (!pop || pop.hidden) return;
    const target = event.target;
    if (target.closest && (target.closest('#popover') || target.closest('#selection-bar'))) return;
    closePopover({ restore: false });
  }, true);

  window.addEventListener('resize', () => {
    const pop = $('#popover');
    if (pop && !pop.hidden && popoverAnchor) {
      placePopover(pop, popoverAnchor);
    }
  });
}

export function showLookupPanel(term, anchor, statusMessage = 'Asking the tutor…') {
  abortActiveStream();
  const pop = $('#popover');
  if (pop && pop.hidden) {
    popoverPreviousFocus = saveFocus();
  }
  popoverAnchor = anchor;
  const popTerm = $('#pop-term');
  popTerm.removeAttribute('lang');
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

export async function lookupWord(word, sentence, slug, anchor, savedTerm, options = {}) {
  const deep = options.deep === true;
  const fresh = options.fresh === true;
  const onSaved = typeof options.onSaved === 'function' ? options.onSaved : null;
  abortActiveStream();
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  lookupController = controller;

  const pop = $('#popover');
  if (pop && pop.hidden) {
    popoverPreviousFocus = saveFocus();
  }
  popoverAnchor = anchor;
  const popTerm = $('#pop-term');
  popTerm.textContent = word;
  setTargetLang(popTerm);
  $('#pop-sub').textContent = deep ? 'asking the tutor…' : 'looking up…';
  $('#pop-body').innerHTML = `<div class="loading"><span class="spinner" aria-hidden="true"></span>
    ${deep ? 'asking the tutor for the full entry' : 'looking up'}</div>`;
  setPopoverBusy(true);
  $('#pop-actions').innerHTML = '';
  pop.hidden = false;
  placePopover(pop, anchor);
  focusPopover(pop);
  announce(deep ? `Asking the tutor for ${word}…` : `Looking up ${word}…`);

  const local = (deep || fresh) ? null : localEntry(word, slug);
  if (local) {
    paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: true, onSaved });
    placePopover(pop, anchor);
  }

  let data;
  try {
    data = await api('/api/word/lookup', {
      method: 'POST',
      body: {
        term: word,
        sentence: sentence || '',
        slug: slug || null,
        deep,
        fresh,
      },
      ...(controller ? { signal: controller.signal } : {}),
    });
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    if (local) {
      paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: false, onSaved });
      return;
    }
    setPopoverBusy(false);
    $('#pop-sub').textContent = '';
    $('#pop-body').innerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    $('#pop-actions').innerHTML = '<button type="button" class="btn sm ghost" id="pop-retry">Retry</button>';
    $('#pop-retry')?.addEventListener('click', () =>
      lookupWord(word, sentence, slug, anchor, savedTerm, { deep, fresh: true, onSaved }));
    placePopover(pop, anchor);
    announce(`Lookup failed: ${err.message}`, { politeness: 'assertive' });
    return;
  }
  if (popoverAnchor !== anchor) return;

  if (data.error) {
    if (local) {
      paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: false, onSaved });
      return;
    }
    setPopoverBusy(false);
    $('#pop-sub').textContent = '';
    const detail = data.detail
      ? `<div class="muted small" style="margin-top:4px;opacity:.8">${escapeHtml(data.detail)}</div>`
      : '';
    $('#pop-body').innerHTML = `<div class="muted small">${escapeHtml(data.error)}</div>${detail}`;
    if (data.retryable) {
      $('#pop-actions').innerHTML = '<button type="button" class="btn sm ghost" id="pop-retry">Retry</button>';
      $('#pop-retry')?.addEventListener('click', () =>
        lookupWord(word, sentence, slug, anchor, savedTerm, { deep, fresh: true, onSaved }));
    }
    placePopover(pop, anchor);
    announce(`Lookup failed: ${data.error}`, { politeness: 'assertive' });
    return;
  }
  paintEntry(data, { word, sentence, slug, anchor, savedTerm, provisional: false, onSaved });
}

function wireSaveButton(data, { word, sentence, slug, savedTerm, onSaved }) {
  const saveBtn = $('#pop-save');
  if (!saveBtn || saveBtn.disabled) return;
  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    const termToSave = data.display || data.term || word;
    const lemmaToSave = data.lemma || data.term || word.toLowerCase();
    const addedKeys = [];
    if (savedTerm && typeof savedTerm.add === 'function') {
      for (const raw of [lemmaToSave, termToSave, word]) {
        const key = raw ? String(raw).toLowerCase() : '';
        if (key && !savedTerm.has(key)) {
          savedTerm.add(key);
          addedKeys.push(key);
        }
      }
    }
    try {
      const result = await api('/api/word/save', {
        method: 'POST',
        body: {
          term: termToSave,
          lemma: lemmaToSave,
          gloss: data.gloss || null,
          pos: data.pos || null,
          note: [data.sense, data.note].filter(Boolean).join('. ') || null,
          reading: data.reading || null,
          hanja: data.hanja || null,
          ipa: data.ipa || null,
          pronunciation_note: data.pronunciation_note || null,
          article_slug: slug,
          context: sentence,
        },
      });
      const activeBtn = $('#pop-save') || saveBtn;
      activeBtn.disabled = true;
      activeBtn.textContent = 'Saved';
      activeBtn.classList.remove('primary');
      const payload = { term: termToSave, lemma: lemmaToSave, word, stage: 'new' };
      if (onSaved) {
        onSaved(payload);
      } else {
        $$('.w').forEach((el) => {
          if (el.dataset.word && el.dataset.word.toLowerCase() === String(termToSave).toLowerCase()) {
            el.classList.add('saved');
          }
        });
      }
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('diglota:word-saved', { detail: payload }));
      }
      toast(`Saved “${data.lemma || word}”. Your deck now holds ${result.total} ${result.total === 1 ? 'word' : 'words'}.`);
      refreshDuePill();
    } catch (err) {
      for (const key of addedKeys) savedTerm.delete(key);
      const activeBtn = $('#pop-save') || saveBtn;
      activeBtn.disabled = false;
      toast(err.message, 'err');
    }
  });
}

function restorePopoverFocus(pop, focusWasInPopover, activeId) {
  if (!focusWasInPopover || !pop) return;
  const current = typeof document !== 'undefined' ? document.activeElement : null;
  if (current && current !== pop && pop.contains(current) && (!activeId || current.id === activeId)) {
    return;
  }
  const target = activeId && typeof document !== 'undefined' ? document.getElementById(activeId) : null;
  restoreFocus(target && pop.contains(target) ? target : pop, pop);
}

export function paintEntry(data, { word, sentence, slug, anchor, savedTerm, provisional, onSaved }) {
  const pop = $('#popover');
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const focusWasInPopover = Boolean(pop && activeEl && (activeEl === pop || pop.contains(activeEl)));
  const activeId = focusWasInPopover && activeEl && activeEl.id ? activeEl.id : '';

  const popTerm = $('#pop-term');
  popTerm.textContent = data.lemma || word;
  setTargetLang(popTerm);
  const source = data.source && data.source !== 'your deck'
    ? (data.source === 'focus' ? 'from this lesson' : `from ${data.source}`)
    : (data.source === 'your deck' ? 'from your deck' : '');
  $('#pop-sub').textContent = [
    data.pos,
    data.display && data.display !== data.lemma ? `as “${data.display}”` : '',
    source,
  ].filter(Boolean).join(', ');

  const bits = [];
  if (data.looked_up_before > 1) {
    bits.push(`<div class="nudge">You have looked this up ${data.looked_up_before} times.
      It is probably worth saving.</div>`);
  }
  const aidBits = [];
  if (data.reading) {
    aidBits.push(`<span class="popover-aid popover-reading" ${targetLangAttr()}>${escapeHtml(data.reading)}</span>`);
  }
  if (data.hanja) {
    aidBits.push(`<span class="popover-aid popover-hanja" lang="zh-Hant">${escapeHtml(data.hanja)}</span>`);
  }
  if (data.ipa) {
    aidBits.push(`<span class="popover-aid popover-ipa">${escapeHtml(data.ipa)}</span>`);
  }
  if (aidBits.length) {
    bits.push(`<div class="popover-aids">${aidBits.join('')}</div>`);
  }
  if (data.pronunciation_note) {
    bits.push(`<div class="popover-pron-note">${escapeHtml(data.pronunciation_note)}</div>`);
  }
  if (data.gloss) bits.push(`<div class="gloss-big">${escapeHtml(data.gloss)}</div>`);
  if (data.sense) bits.push(`<div class="small muted">${escapeHtml(data.sense)}</div>`);
  if (data.note) bits.push(`<div style="margin-top:8px">${escapeHtml(data.note)}</div>`);
  if (data.example) {
    bits.push(`<div class="popover-example-block" style="margin-top:10px">
      <div class="popover-example-row">
        <div class="ex" ${targetLangAttr()}>${escapeHtml(data.example)}</div>
        <button type="button" class="btn ghost xs pop-ex-hear" id="pop-ex-say" aria-label="Hear example sentence" title="Hear example sentence">Hear</button>
      </div>
      <div class="ex-en">${escapeHtml(data.example_en || '')}</div></div>`);
  }
  if (data.related && data.related.length) {
    bits.push(`<div style="margin-top:9px" class="small muted">also: ${data.related.map((term) => `<span ${targetLangAttr()}>${escapeHtml(term)}</span>`).join(', ')}</div>`);
  }
  if (provisional) {
    bits.push('<div class="loading" style="margin-top:8px"><span class="spinner" aria-hidden="true"></span> full entry</div>');
  }
  $('#pop-body').innerHTML = bits.join('') || '<div class="muted small">No entry.</div>';
  setPopoverBusy(Boolean(provisional));
  const exSayBtn = $('#pop-ex-say');
  if (exSayBtn && data.example) {
    exSayBtn.addEventListener('click', () => speak(data.example, 'target'));
  }

  const lemmaKey = String(data.lemma || '').toLowerCase();
  const displayKey = String(data.display || data.term || word || '').toLowerCase();
  const already = Boolean(
    savedTerm && (
      (lemmaKey && savedTerm.has(lemmaKey))
      || (displayKey && savedTerm.has(displayKey))
      || (word && savedTerm.has(String(word).toLowerCase()))
    ),
  );

  if (provisional) {
    $('#pop-actions').innerHTML = `
      <button type="button" class="btn sm ${already ? '' : 'primary'}" id="pop-save" ${already ? 'disabled' : ''}>
        ${already ? 'Saved' : 'Save word'}
      </button>
      <button type="button" class="btn sm ghost" id="pop-say">Hear it</button>`;
    $('#pop-say').addEventListener('click', () => speak(data.display || word));
    wireSaveButton(data, { word, sentence, slug, savedTerm, onSaved });
    placePopover(pop, anchor);
    restorePopoverFocus(pop, focusWasInPopover, activeId);
    return;
  }

  const fromCorpus = !data.model && !data.error;
  $('#pop-actions').innerHTML = `
    <button type="button" class="btn sm ${already ? '' : 'primary'}" id="pop-save" ${already ? 'disabled' : ''}>
      ${already ? 'Saved' : 'Save word'}
    </button>
    <button type="button" class="btn sm ghost" id="pop-say">Hear it</button>
    ${fromCorpus
      ? '<button type="button" class="btn sm ghost" id="pop-deep" title="Ask the tutor for the lemma, an example and a note">Full entry</button>'
      : ''}
    <button type="button" class="btn sm ghost" id="pop-explain">Explain</button>`;

  if ($('#pop-deep')) {
    $('#pop-deep').addEventListener('click', () =>
      lookupWord(word, sentence, slug, anchor, savedTerm, { deep: true, onSaved }));
  }
  $('#pop-explain').addEventListener('click', () => explainPassage(data.display || word, sentence, anchor));
  $('#pop-say').addEventListener('click', () => speak(data.display || word));
  wireSaveButton(data, { word, sentence, slug, savedTerm, onSaved });

  placePopover(pop, anchor);
  restorePopoverFocus(pop, focusWasInPopover, activeId);
  const summary = data.gloss ? `${data.lemma || word}: ${data.gloss}` : `Lookup ready for ${data.lemma || word}`;
  announce(summary);
}

export async function explainPassage(text, sentence, anchor) {
  const body = $('#pop-body');
  if (!body) return;
  const controller = startStreamController();
  const existing = $('#pop-explain-out', body);
  if (existing) existing.remove();
  setPopoverBusy(true);
  announce('Working out the grammar…');
  body.insertAdjacentHTML('beforeend',
    '<div class="explanation" id="pop-explain-out"><div class="loading">'
    + '<span class="spinner" aria-hidden="true"></span> working out the grammar</div></div>');
  placePopover($('#popover'), anchor);

  let acc = '';
  const scheduler = createFrameScheduler(() => {
    if (popoverAnchor !== anchor) return;
    const out = $('#pop-explain-out');
    if (out) out.innerHTML = mdBlock(acc);
    placePopover($('#popover'), anchor);
  });
  activeStreamScheduler = scheduler;

  try {
    await streamSse('/api/explain/stream', { text, sentence, question: null }, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        scheduler.schedule();
      },
      onDone(payload) {
        scheduler.cancel();
        if (popoverAnchor !== anchor) return;
        const finalText = (payload && typeof payload.explanation === 'string' && payload.explanation) || acc;
        const out = $('#pop-explain-out');
        if (out) out.innerHTML = mdBlock(finalText);
        setPopoverBusy(false);
        placePopover($('#popover'), anchor);
        announce('Grammar explanation ready.');
      },
    });
  } catch (err) {
    scheduler.cancel();
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    setPopoverBusy(false);
    const out = $('#pop-explain-out');
    if (out) out.outerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    placePopover($('#popover'), anchor);
    announce(`Explanation failed: ${err.message}`, { politeness: 'assertive' });
  } finally {
    scheduler.cancel();
    if (activeStreamScheduler === scheduler) activeStreamScheduler = null;
  }
}

export async function streamSelectionExplain(text, anchor) {
  showLookupPanel(text, anchor, 'Explaining grammar…');
  const controller = startStreamController();
  let acc = '';
  let rendered = false;
  const scheduler = createFrameScheduler(() => {
    if (popoverAnchor !== anchor) return;
    if (!rendered) {
      rendered = true;
      $('#pop-sub').textContent = 'grammar';
      $('#pop-body').innerHTML = '<div class="explanation" id="pop-stream-out"></div>';
    }
    const out = $('#pop-stream-out');
    if (out) out.innerHTML = mdBlock(acc);
    placePopover($('#popover'), anchor);
  });
  activeStreamScheduler = scheduler;

  try {
    await streamSse('/api/explain/stream', { text, sentence: text, question: null }, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        scheduler.schedule();
      },
      onDone(payload) {
        scheduler.cancel();
        if (popoverAnchor !== anchor) return;
        const finalText = (payload && typeof payload.explanation === 'string' && payload.explanation) || acc;
        setLookupPanel(text, 'grammar', `<div class="explanation">${mdBlock(finalText)}</div>`);
        announce('Grammar explanation ready.');
      },
    });
  } catch (err) {
    scheduler.cancel();
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    setLookupPanel(text, '', `<div class="muted small">${escapeHtml(err.message)}</div>`);
    announce(`Explanation failed: ${err.message}`, { politeness: 'assertive' });
  } finally {
    scheduler.cancel();
    if (activeStreamScheduler === scheduler) activeStreamScheduler = null;
  }
}

export async function streamSelectionTranslate(text, target, anchor) {
  const base = baseName();
  const targetLang = targetName();
  const otherLang = target.toLowerCase() === base.toLowerCase() ? targetLang : base;

  showLookupPanel(text, anchor, `Translating into ${target}…`);
  $('#pop-sub').textContent = `into ${target}`;
  const actions = $('#pop-actions');
  if (actions) {
    actions.innerHTML = `<button type="button" class="btn sm ghost" id="pop-swap-dir">Switch to ${escapeHtml(otherLang)}</button>`;
    $('#pop-swap-dir')?.addEventListener('click', () => {
      streamSelectionTranslate(text, otherLang, anchor);
    });
  }
  placePopover($('#popover'), anchor);

  const controller = startStreamController();
  let acc = '';
  let rendered = false;
  const scheduler = createFrameScheduler(() => {
    if (popoverAnchor !== anchor) return;
    if (!rendered) {
      rendered = true;
      $('#pop-body').innerHTML = `<div class="gloss-big" id="pop-trans-out"></div>
        <div class="small muted" style="margin-top:6px">translated into ${escapeHtml(target)}</div>`;
    }
    const out = $('#pop-trans-out');
    if (out) out.textContent = acc;
    placePopover($('#popover'), anchor);
  });
  activeStreamScheduler = scheduler;

  try {
    await streamSse('/api/translate/stream', { text, target }, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        scheduler.schedule();
      },
      onDone(payload) {
        scheduler.cancel();
        if (popoverAnchor !== anchor) return;
        const finalText = (payload && typeof payload.translation === 'string') ? payload.translation : acc;
        setLookupPanel(
          text,
          `into ${target}`,
          `<div class="gloss-big">${escapeHtml(finalText)}</div>
           <div class="small muted" style="margin-top:6px">translated into ${escapeHtml(target)}</div>`,
        );
        announce(`Translation into ${target} ready.`);
      },
    });
  } catch (err) {
    scheduler.cancel();
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    setLookupPanel(text, '', `<div class="muted small">${escapeHtml(err.message)}</div>`);
    announce(`Translation failed: ${err.message}`, { politeness: 'assertive' });
  } finally {
    scheduler.cancel();
    if (activeStreamScheduler === scheduler) activeStreamScheduler = null;
  }
}

export function hideSelectionBar() {
  const bar = $('#selection-bar');
  if (bar) bar.hidden = true;
  cachedSelectionText = '';
  cachedSelectionRect = null;
  interactingWithSelectionBar = false;
}

export function focusSelectionBar() {
  const bar = $('#selection-bar');
  if (!bar || bar.hidden) return false;
  const firstBtn = $('button:not([disabled])', bar);
  if (!firstBtn) return false;
  interactingWithSelectionBar = true;
  firstBtn.focus();
  return true;
}

function captureSelectionRect() {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
  const r = selection.getRangeAt(0).getBoundingClientRect();
  if (!r.width && !r.height) return null;
  return {
    left: r.left,
    right: r.right,
    top: r.top,
    bottom: r.bottom,
    width: r.width,
    height: r.height,
  };
}

function showSelectionBar() {
  const bar = $('#selection-bar');
  if (!bar) return;
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed) {
    if (!bar.hidden && bar.contains(document.activeElement)) return;
    hideSelectionBar();
    return;
  }
  const text = extractSelectionPlainText(selection);
  const prose = $('#prose');
  if (
    !text
    || text.length < minWordLength()
    || !prose
    || !selection.anchorNode
    || !selection.focusNode
    || !prose.contains(selection.anchorNode)
    || !prose.contains(selection.focusNode)
  ) {
    if (!bar.hidden && bar.contains(document.activeElement)) return;
    hideSelectionBar();
    return;
  }
  const rect = captureSelectionRect();
  if (!rect) {
    if (!bar.hidden && bar.contains(document.activeElement)) return;
    hideSelectionBar();
    return;
  }

  cachedSelectionText = text;
  cachedSelectionRect = rect;
  bar.hidden = false;
  const width = bar.offsetWidth || 220;
  const topbarH = currentHeaderHeight();
  const left = Math.max(window.scrollX + 12, Math.min(
    rect.left + window.scrollX + rect.width / 2 - width / 2,
    window.scrollX + window.innerWidth - width - 12,
  ));
  let top = rect.top + window.scrollY - bar.offsetHeight - 8;
  if (rect.top - bar.offsetHeight - 8 < topbarH + 4) {
    top = rect.bottom + window.scrollY + 8;
  }
  bar.style.left = `${Math.round(left)}px`;
  bar.style.top = `${Math.round(top)}px`;
}

function scheduleSelectionBar() {
  clearTimeout(selectionBarTimer);
  selectionBarTimer = setTimeout(() => {
    if (!interactingWithSelectionBar) showSelectionBar();
  }, 55);
}

export function wireSelectionBar() {
  hideSelectionBar();

  if (selectionBarBound) return;
  selectionBarBound = true;

  const bar = $('#selection-bar');
  if (bar) {
    bar.addEventListener('mousedown', () => { interactingWithSelectionBar = true; });
    bar.addEventListener('focusin', () => { interactingWithSelectionBar = true; });
    bar.addEventListener('focusout', (event) => {
      const next = event.relatedTarget;
      if (next && bar.contains(next)) return;
      interactingWithSelectionBar = false;
      setTimeout(() => {
        if (bar.contains(document.activeElement)) return;
        const sel = window.getSelection();
        if (!sel || sel.isCollapsed) hideSelectionBar();
      }, 0);
    });
    bar.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
      const buttons = $$('button:not([disabled])', bar);
      if (!buttons.length) return;
      const idx = buttons.indexOf(document.activeElement);
      if (idx < 0) return;
      event.preventDefault();
      const delta = event.key === 'ArrowRight' ? 1 : -1;
      buttons[(idx + delta + buttons.length) % buttons.length].focus();
    });
  }

  $$('#selection-bar button').forEach((button) => button.addEventListener('mousedown', (event) => {
    interactingWithSelectionBar = true;
    event.preventDefault();
  }));

  $$('#selection-bar button').forEach((button) => button.addEventListener('click', async () => {
    const selection = window.getSelection();
    const liveText = extractSelectionPlainText(selection);
    const text = liveText || cachedSelectionText;
    const anchorRect = captureSelectionRect() || cachedSelectionRect;
    interactingWithSelectionBar = false;
    hideSelectionBar();
    if (!text) return;

    if (button.dataset.sel === 'speak') { speak(text, 'auto'); return; }

    const anchor = anchorRect || $('#prose');
    if (button.dataset.sel === 'translate') {
      await streamSelectionTranslate(text, selectionTarget(text), anchor);
    } else {
      await streamSelectionExplain(text, anchor);
    }
  }));

  document.addEventListener('mouseup', () => {
    interactingWithSelectionBar = false;
    setTimeout(showSelectionBar, 0);
  });
  document.addEventListener('keyup', (event) => {
    if (event.shiftKey || event.key === 'Shift' || event.key.startsWith('Arrow')) {
      scheduleSelectionBar();
    }
  });
  document.addEventListener('selectionchange', () => {
    if (!interactingWithSelectionBar) scheduleSelectionBar();
  });
  document.addEventListener('scroll', hideSelectionBar, { passive: true });
}
