/**
 * Overlays: modal dialog, word lookup / tutor popover, and reader selection toolbar.
 */

import { $, $$, escapeHtml, mdBlock, toast } from '../lib/dom.js';
import { api, localEntry } from '../lib/api.js';
import { refreshDuePill } from '../lib/state.js';
import { speak } from '../lib/speech.js';
import { baseName, selectionTarget, targetName } from '../lib/language.js';

let popoverAnchor = null;
let lookupController = null;
let readerSlug = null;
let selectionBarBound = false;
let overlaysInitialized = false;
let interactingWithSelectionBar = false;
let selectionBarTimer = null;
let modalPreviousFocus = null;

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

function getFocusable(root) {
  if (!root) return [];
  return $$(FOCUSABLE_SELECTOR, root).filter((el) => !el.closest('[hidden]') && el.getAttribute('aria-hidden') !== 'true');
}

function trapModalTab(event) {
  if (event.key !== 'Tab') return;
  const modal = $('#modal');
  if (!modal || modal.hidden) return;
  const card = $('.modal-card', modal);
  if (!card) return;
  const focusables = getFocusable(card);
  if (!focusables.length) {
    event.preventDefault();
    card.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;
  if (event.shiftKey) {
    if (active === first || active === card || !card.contains(active)) {
      event.preventDefault();
      last.focus();
    }
  } else if (active === last || !card.contains(active)) {
    event.preventDefault();
    first.focus();
  }
}

export function openModal(title, bodyHtml) {
  const modal = $('#modal');
  if (!modal) return;
  if (modal.hidden && typeof document !== 'undefined') {
    modalPreviousFocus = document.activeElement;
  }
  $('#modal-title').textContent = title;
  $('#modal-body').innerHTML = bodyHtml;
  modal.hidden = false;
  const card = $('.modal-card', modal);
  if (card) {
    const focusables = getFocusable(card);
    const target = focusables[0] || card;
    if (typeof target.focus === 'function') target.focus();
  }
}

export function closeModal() {
  const modal = $('#modal');
  if (modal) modal.hidden = true;
  const prev = modalPreviousFocus;
  modalPreviousFocus = null;
  if (prev && prev.isConnected && typeof prev.focus === 'function') {
    prev.focus();
  }
}

function abortActiveStream() {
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

function currentTopbarHeight() {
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
  const topbarH = currentTopbarHeight();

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

export function closePopover() {
  const pop = $('#popover');
  if (pop) pop.hidden = true;
  abortActiveStream();
  popoverAnchor = null;
}

export function initOverlays() {
  if (overlaysInitialized || typeof document === 'undefined') return;
  overlaysInitialized = true;

  $('#modal-close')?.addEventListener('click', closeModal);
  $('#modal')?.addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
  $('#modal')?.addEventListener('keydown', trapModalTab);
  $('#pop-close')?.addEventListener('click', closePopover);

  /* Clicking anywhere else dismisses the panel.
   *
   * Bound on `mousedown` in the capture phase rather than on `click`, because
   * clicking a *different* word has to close this panel and open that one, and
   * both happen on the same gesture: mousedown closes, click reopens. A `click`
   * handler on the document would run after the word's own handler and shut the
   * panel it had just opened. */
  document.addEventListener('mousedown', (event) => {
    const pop = $('#popover');
    if (!pop || pop.hidden) return;
    const target = event.target;
    if (target.closest && (target.closest('#popover') || target.closest('#selection-bar'))) return;
    closePopover();
  }, true);

  window.addEventListener('resize', () => {
    const pop = $('#popover');
    if (pop && !pop.hidden && popoverAnchor) {
      placePopover(pop, popoverAnchor);
    }
  });
}

/* The popover doubles as the panel for selection actions, so a translation and
   a dictionary entry look and behave the same way. */
export function showLookupPanel(term, anchor) {
  abortActiveStream();
  const pop = $('#popover');
  popoverAnchor = anchor;
  $('#pop-term').textContent = term.length > 60 ? `${term.slice(0, 60)}…` : term;
  $('#pop-sub').textContent = 'working…';
  $('#pop-body').innerHTML = '<div class="loading"><span class="spinner"></span> asking the tutor</div>';
  $('#pop-actions').innerHTML = '';
  pop.hidden = false;
  placePopover(pop, anchor);
}

export function setLookupPanel(term, sub, bodyHtml) {
  $('#pop-term').textContent = term.length > 60 ? `${term.slice(0, 60)}…` : term;
  $('#pop-sub').textContent = sub;
  $('#pop-body').innerHTML = bodyHtml;
  const pop = $('#popover');
  if (pop && !pop.hidden && popoverAnchor) placePopover(pop, popoverAnchor);
}

export async function lookupWord(word, sentence, slug, anchor, savedTerm, options = {}) {
  const deep = options.deep === true;
  const fresh = options.fresh === true;
  const onSaved = typeof options.onSaved === 'function' ? options.onSaved : null;
  if (lookupController) {
    try { lookupController.abort(); } catch {}
  }
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  lookupController = controller;

  const pop = $('#popover');
  popoverAnchor = anchor;
  $('#pop-term').textContent = word;
  $('#pop-sub').textContent = deep ? 'asking the tutor…' : 'looking up…';
  $('#pop-body').innerHTML = `<div class="loading"><span class="spinner"></span>
    ${deep ? 'asking the tutor for the full entry' : 'looking up'}</div>`;
  $('#pop-actions').innerHTML = '';
  pop.hidden = false;
  placePopover(pop, anchor);

  const local = (deep || fresh) ? null : localEntry(word, slug);
  if (local) {
    paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: true, onSaved });
    placePopover(pop, anchor);
  }

  let data;
  try {
    data = await api(`/api/word/lookup?term=${encodeURIComponent(word)}`
      + `&sentence=${encodeURIComponent(sentence)}`
      + `&slug=${encodeURIComponent(slug)}`
      + `${deep ? '&deep=true' : ''}${fresh ? '&fresh=true' : ''}`,
    controller ? { signal: controller.signal } : {});
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    if (local) {
      paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: false, onSaved });
      return;
    }
    $('#pop-sub').textContent = '';
    $('#pop-body').innerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    $('#pop-actions').innerHTML = '<button class="btn sm ghost" id="pop-retry">Retry</button>';
    $('#pop-retry')?.addEventListener('click', () =>
      lookupWord(word, sentence, slug, anchor, savedTerm, { deep, fresh: true, onSaved }));
    placePopover(pop, anchor);
    return;
  }
  if (popoverAnchor !== anchor) return;

  if (data.error) {
    if (local) {
      paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: false, onSaved });
      return;
    }
    $('#pop-sub').textContent = '';
    const detail = data.detail
      ? `<div class="muted small" style="margin-top:4px;opacity:.8">${escapeHtml(data.detail)}</div>`
      : '';
    $('#pop-body').innerHTML = `<div class="muted small">${escapeHtml(data.error)}</div>${detail}`;
    if (data.retryable) {
      $('#pop-actions').innerHTML = '<button class="btn sm ghost" id="pop-retry">Retry</button>';
      $('#pop-retry')?.addEventListener('click', () =>
        lookupWord(word, sentence, slug, anchor, savedTerm, { deep, fresh: true, onSaved }));
    }
    placePopover(pop, anchor);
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

export function paintEntry(data, { word, sentence, slug, anchor, savedTerm, provisional, onSaved }) {
  $('#pop-term').textContent = data.lemma || word;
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
  if (data.gloss) bits.push(`<div class="gloss-big">${escapeHtml(data.gloss)}</div>`);
  if (data.sense) bits.push(`<div class="small muted">${escapeHtml(data.sense)}</div>`);
  if (data.note) bits.push(`<div style="margin-top:8px">${escapeHtml(data.note)}</div>`);
  if (data.example) {
    bits.push(`<div style="margin-top:10px">
      <div class="ex">${escapeHtml(data.example)}</div>
      <div class="ex-en">${escapeHtml(data.example_en || '')}</div></div>`);
  }
  if (data.related && data.related.length) {
    bits.push(`<div style="margin-top:9px" class="small muted">also: ${data.related.map(escapeHtml).join(', ')}</div>`);
  }
  if (data.quotes && data.quotes.length) {
    bits.push(`<div class="pop-quotes">
      <div class="small muted">In your quotes</div>
      ${data.quotes.slice(0, 2).map((quote) => `<div class="pop-quote">${escapeHtml(
        quote.es.length > 96 ? `${quote.es.slice(0, 96)}…` : quote.es)}</div>`).join('')}
      <a class="small" href="#/quotes">${data.quotes.length === 1 ? 'See that sentence' : 'See those sentences'}</a>
    </div>`);
  }
  if (provisional) {
    bits.push('<div class="loading" style="margin-top:8px"><span class="spinner"></span> full entry</div>');
  }
  $('#pop-body').innerHTML = bits.join('') || '<div class="muted small">No entry.</div>';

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
      <button class="btn sm ${already ? '' : 'primary'}" id="pop-save" ${already ? 'disabled' : ''}>
        ${already ? 'Saved' : 'Save word'}
      </button>
      <button class="btn sm ghost" id="pop-say">Hear it</button>`;
    $('#pop-say').addEventListener('click', () => speak(data.display || word));
    wireSaveButton(data, { word, sentence, slug, savedTerm, onSaved });
    placePopover($('#popover'), anchor);
    return;
  }

  const fromCorpus = !data.model && !data.error;
  $('#pop-actions').innerHTML = `
    <button class="btn sm ${already ? '' : 'primary'}" id="pop-save" ${already ? 'disabled' : ''}>
      ${already ? 'Saved' : 'Save word'}
    </button>
    <button class="btn sm ghost" id="pop-say">Hear it</button>
    ${fromCorpus
      ? '<button class="btn sm ghost" id="pop-deep" title="Ask the tutor for the lemma, an example and a note">Full entry</button>'
      : ''}
    <button class="btn sm ghost" id="pop-explain">Explain</button>`;

  if ($('#pop-deep')) {
    $('#pop-deep').addEventListener('click', () =>
      lookupWord(word, sentence, slug, anchor, savedTerm, { deep: true, onSaved }));
  }
  $('#pop-explain').addEventListener('click', () => explainPassage(data.display || word, sentence, anchor));
  $('#pop-say').addEventListener('click', () => speak(data.display || word));
  wireSaveButton(data, { word, sentence, slug, savedTerm, onSaved });

  placePopover($('#popover'), anchor);
}

/* Ask for a grammar explanation and append it to whichever panel is open --
   the word popover or the selection toolbar's. Kept as its own function
   because both call it. */
export async function explainPassage(text, sentence, anchor) {
  const body = $('#pop-body');
  if (!body) return;
  const controller = startStreamController();
  const existing = $('#pop-explain-out', body);
  if (existing) existing.remove();
  body.insertAdjacentHTML('beforeend',
    '<div class="explanation" id="pop-explain-out"><div class="loading">'
    + '<span class="spinner"></span> working out the grammar</div></div>');
  placePopover($('#popover'), anchor);

  let acc = '';
  try {
    await streamSse('/api/explain/stream', { text, sentence, question: null }, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        const out = $('#pop-explain-out');
        if (out) out.innerHTML = mdBlock(acc);
        placePopover($('#popover'), anchor);
      },
      onDone(payload) {
        if (popoverAnchor !== anchor) return;
        const finalText = (payload && typeof payload.explanation === 'string' && payload.explanation) || acc;
        const out = $('#pop-explain-out');
        if (out) out.innerHTML = mdBlock(finalText);
        placePopover($('#popover'), anchor);
      },
    });
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    const out = $('#pop-explain-out');
    if (out) out.outerHTML = `<div class="muted small">${escapeHtml(err.message)}</div>`;
    placePopover($('#popover'), anchor);
  }
}

async function streamSelectionExplain(text, anchor) {
  showLookupPanel(text, anchor);
  const controller = startStreamController();
  let acc = '';
  let rendered = false;
  try {
    await streamSse('/api/explain/stream', { text, sentence: text, question: null }, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        if (!rendered) {
          rendered = true;
          $('#pop-sub').textContent = 'grammar';
          $('#pop-body').innerHTML = '<div class="explanation" id="pop-stream-out"></div>';
        }
        const out = $('#pop-stream-out');
        if (out) out.innerHTML = mdBlock(acc);
        placePopover($('#popover'), anchor);
      },
      onDone(payload) {
        if (popoverAnchor !== anchor) return;
        const finalText = (payload && typeof payload.explanation === 'string' && payload.explanation) || acc;
        setLookupPanel(text, 'grammar', `<div class="explanation">${mdBlock(finalText)}</div>`);
      },
    });
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    setLookupPanel(text, '', `<div class="muted small">${escapeHtml(err.message)}</div>`);
  }
}

async function streamSelectionTranslate(text, target, anchor) {
  const base = baseName();
  const targetLang = targetName();
  const otherLang = target.toLowerCase() === base.toLowerCase() ? targetLang : base;

  showLookupPanel(text, anchor);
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
  try {
    await streamSse('/api/translate/stream', { text, target }, {
      signal: controller ? controller.signal : undefined,
      onDelta(chunk) {
        if (popoverAnchor !== anchor) return;
        acc += chunk;
        if (!rendered) {
          rendered = true;
          $('#pop-body').innerHTML = `<div class="gloss-big" id="pop-trans-out"></div>
            <div class="small muted" style="margin-top:6px">translated into ${escapeHtml(target)}</div>`;
        }
        const out = $('#pop-trans-out');
        if (out) out.textContent = acc;
        placePopover($('#popover'), anchor);
      },
      onDone(payload) {
        if (popoverAnchor !== anchor) return;
        const finalText = (payload && typeof payload.translation === 'string') ? payload.translation : acc;
        setLookupPanel(
          text,
          `into ${target}`,
          `<div class="gloss-big">${escapeHtml(finalText)}</div>
           <div class="small muted" style="margin-top:6px">translated into ${escapeHtml(target)}</div>`,
        );
      },
    });
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (popoverAnchor !== anchor) return;
    setLookupPanel(text, '', `<div class="muted small">${escapeHtml(err.message)}</div>`);
  }
}

/* selection toolbar -------------------------------------------------------- */

export function hideSelectionBar() {
  const bar = $('#selection-bar');
  if (bar) bar.hidden = true;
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
  if (!selection || selection.isCollapsed) { hideSelectionBar(); return; }
  const text = selection.toString().trim();
  const prose = $('#prose');
  if (!text || text.length < 2 || !prose || !prose.contains(selection.anchorNode)) {
    hideSelectionBar();
    return;
  }
  const rect = captureSelectionRect();
  if (!rect) { hideSelectionBar(); return; }

  bar.hidden = false;
  const width = bar.offsetWidth || 260;
  const topbarH = currentTopbarHeight();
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

export function wireSelectionBar(slug) {
  readerSlug = slug;
  hideSelectionBar();

  if (selectionBarBound) return;
  selectionBarBound = true;

  const bar = $('#selection-bar');
  if (bar) {
    bar.addEventListener('mousedown', () => { interactingWithSelectionBar = true; });
  }

  $$('#selection-bar button').forEach((button) => button.addEventListener('mousedown', (event) => {
    interactingWithSelectionBar = true;
    event.preventDefault();   // keep the selection alive through the click
  }));

  $$('#selection-bar button').forEach((button) => button.addEventListener('click', async () => {
    const selection = window.getSelection();
    const text = (selection ? selection.toString() : '').trim();
    const anchorRect = captureSelectionRect();
    interactingWithSelectionBar = false;
    hideSelectionBar();
    if (!text) return;

    if (button.dataset.sel === 'speak') { speak(text); return; }
    if (button.dataset.sel === 'quote') { await keepSelection(readerSlug); return; }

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

/* Keeping a sentence ------------------------------------------------------- */

function nodeOf(node) {
  return node && node.nodeType === 3 ? node.parentElement : node;
}

function sentenceText(el) {
  const clone = el.cloneNode(true);
  clone.querySelectorAll('.gloss, .sent-play').forEach((node) => node.remove());
  return clone.textContent.replace(/\s+/g, ' ').trim();
}

function selectedSentences() {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return [];
  const range = selection.getRangeAt(0);
  const prose = $('#prose');
  if (!prose) return [];
  const first = nodeOf(range.startContainer) && nodeOf(range.startContainer).closest('.sent');
  const last = nodeOf(range.endContainer) && nodeOf(range.endContainer).closest('.sent');
  if (!first || !last || !prose.contains(first) || !prose.contains(last)) return [];

  const all = $$('.sent', prose);
  const from = all.indexOf(first);
  const to = all.indexOf(last);
  if (from < 0 || to < 0) return [];

  const groups = new Map();
  for (let i = Math.min(from, to); i <= Math.max(from, to); i += 1) {
    const block = all[i].closest('[data-block]');
    if (!block) continue;
    const key = block.dataset.block;
    if (!groups.has(key)) groups.set(key, []);
    const text = sentenceText(all[i]);
    if (text) groups.get(key).push(text);
  }
  return [...groups.entries()].map(([block, parts]) => ({
    block_index: Number(block), text: parts.join(' '),
  }));
}

export async function keepSelection(slug) {
  const parts = selectedSentences();
  if (!parts.length) { toast('Select a sentence first'); return; }
  window.getSelection().removeAllRanges();
  hideSelectionBar();

  let kept = 0;
  let already = 0;
  let reason = '';
  for (const part of parts) {
    try {
      const result = await api('/api/quote', { method: 'POST', body: { slug, ...part } });
      if (result.created) kept += 1; else already += 1;
    } catch (err) {
      reason = err.message;
    }
  }
  if (kept) {
    toast(kept === 1 ? 'Kept that sentence' : `Kept ${kept} sentences`);
  } else if (already && !reason) {
    toast('That sentence is already in your quotes');
  } else if (reason) {
    toast(reason, 'err');
  }
}
