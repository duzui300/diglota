import { $, announce, escapeHtml } from '../lib/dom.js';
import { renderInlineAidHtml } from '../lib/inline-aid.js';
import { mdBlock } from '../lib/markdown.js';
import { api } from '../lib/api.js';
import { logWarn } from '../lib/diag.js';
import { localEntry } from '../lib/glossary-cache.js';
import { speak } from '../lib/speech.js';
import { baseTextAttrs, setTargetLang, targetTextAttrs } from '../lib/language.js';
import {
  focusPopover,
  getPopoverAnchor,
  placePopover,
  preparePopoverOpen,
  restorePopoverFocus,
  runPopoverStream,
  setPopoverBusy,
  startStreamController,
} from './popover-shell.js';
import {
  buildEntryBodyHtml,
  formatEntrySource,
  renderEntryActions,
  renderLookupFailure,
} from './lookup-entry-view.js';

export {
  closePopover,
  consumeDismissedPopoverAnchor,
  createFrameScheduler,
  currentHeaderHeight,
  initPopoverListeners,
  placePopover,
  runPopoverStream,
  setLookupPanel,
  showLookupPanel,
} from './popover-shell.js';

function openLookupLoading(word, anchor, deep, pair = null) {
  const pop = preparePopoverOpen(anchor);
  const popTerm = $('#pop-term');
  popTerm.innerHTML = renderInlineAidHtml(word, pair || undefined);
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

function restoreFallbackWithNotice(pop, anchor, fallbackEntry, ctx, { message, detail, retryable, onRetry }) {
  paintEntry(fallbackEntry, { ...ctx, quiet: true });
  const body = $('#pop-body');
  if (body) {
    $('#pop-lookup-notice', body)?.remove();
    const detailHtml = detail
      ? `<div class="muted small" style="margin-top:4px;opacity:.8">${escapeHtml(detail)}</div>`
      : '';
    const retryHtml = retryable
      ? '<div style="margin-top:6px"><button type="button" class="btn sm ghost" id="pop-retry">Retry</button></div>'
      : '';
    const noticeHtml = `<div class="popover-lookup-notice" id="pop-lookup-notice" role="status" style="margin-top:10px;padding-top:8px;border-top:1px solid var(--border, rgba(128,128,128,.2))"><div class="muted small">${escapeHtml(message)}</div>${detailHtml}${retryHtml}</div>`;
    if (typeof body.insertAdjacentHTML === 'function') {
      body.insertAdjacentHTML('beforeend', noticeHtml);
    } else {
      body.innerHTML += noticeHtml;
    }
    if (retryable && onRetry) {
      $('#pop-retry')?.addEventListener('click', onRetry);
    }
  }
  placePopover(pop, anchor);
  announce(`Lookup failed: ${message}`, { politeness: 'assertive' });
}

export async function lookupWord(word, sentence, slug, anchor, savedTerm, options = {}) {
  const deep = options.deep === true;
  const fresh = options.fresh === true;
  const onSaved = typeof options.onSaved === 'function' ? options.onSaved : null;
  const pair = options.pair || null;
  const contextRuns = Array.isArray(options.contextRuns) && options.contextRuns.length ? options.contextRuns : null;
  const fallbackEntry = options.fallbackEntry || null;
  const controller = startStreamController();
  const pop = openLookupLoading(word, anchor, deep, pair);

  const local = (deep || fresh)
    ? null
    : localEntry(word, slug, pair ? { pair } : null);
  const deepFallback = deep
    ? (fallbackEntry || localEntry(word, slug, pair ? { pair } : null))
    : null;
  if (local) {
    paintEntry(local, { word, sentence, slug, anchor, savedTerm, provisional: true, onSaved, pair, contextRuns });
    placePopover(pop, anchor);
  }

  const retry = () => lookupWord(word, sentence, slug, anchor, savedTerm, {
    deep,
    fresh: true,
    onSaved,
    pair,
    contextRuns,
    ...(deepFallback ? { fallbackEntry: deepFallback } : {}),
  });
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
    if (err?.name === 'AbortError' || getPopoverAnchor() !== anchor) return;
    logWarn('lookup-popover', deep ? 'Deep word lookup failed' : 'Word lookup failed', err, {
      ...(slug ? { slug } : {}),
      ...(pair?.id ? { pair: pair.id } : {}),
      deep,
    });
    if (local) { paintEntry(local, ctx); return; }
    if (deepFallback) {
      restoreFallbackWithNotice(pop, anchor, deepFallback, ctx, {
        message: err.message,
        retryable: true,
        onRetry: retry,
      });
      return;
    }
    renderLookupFailure(pop, anchor, { message: err.message, retryable: true, onRetry: retry });
    return;
  }
  if (getPopoverAnchor() !== anchor) return;
  if (data.error) {
    const lookupErr = {
      message: data.error,
      ...(typeof data.request_id === 'string' && data.request_id.trim() ? { requestId: data.request_id.trim() } : {}),
    };
    logWarn('lookup-popover', deep ? 'Deep word lookup returned error' : 'Word lookup returned error', lookupErr, {
      ...(slug ? { slug } : {}),
      ...(pair?.id ? { pair: pair.id } : {}),
      deep,
    });
    if (local) { paintEntry(local, ctx); return; }
    if (deepFallback) {
      restoreFallbackWithNotice(pop, anchor, deepFallback, ctx, {
        message: data.error,
        detail: data.detail,
        retryable: Boolean(data.retryable),
        onRetry: retry,
      });
      return;
    }
    renderLookupFailure(pop, anchor, { message: data.error, detail: data.detail, retryable: Boolean(data.retryable), onRetry: retry });
    return;
  }
  paintEntry(data, ctx);
}

export function paintEntry(data, ctx) {
  const { word, sentence, slug, anchor, savedTerm, provisional, onSaved, pair = null, contextRuns = null, quiet = false } = ctx;
  const pop = $('#popover');
  const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
  const focusWasInPopover = Boolean(pop && activeEl && (activeEl === pop || pop.contains(activeEl)));
  const activeId = focusWasInPopover && activeEl?.id ? activeEl.id : '';

  const popTerm = $('#pop-term');
  popTerm.innerHTML = renderInlineAidHtml(data.lemma || word, pair || undefined);
  setTargetLang(popTerm, pair || undefined);
  const entrySource = formatEntrySource(data.source);
  $('#pop-sub').innerHTML = [
    data.pos ? escapeHtml(data.pos) : '',
    data.display && data.display !== data.lemma
      ? `as “<span ${targetTextAttrs(pair || undefined)}>${renderInlineAidHtml(data.display, pair || undefined)}</span>”`
      : '',
    entrySource ? escapeHtml(entrySource) : '',
  ].filter(Boolean).join(', ');

  $('#pop-body').innerHTML = buildEntryBodyHtml(data, provisional, pair);
  setPopoverBusy(Boolean(provisional));
  if ($('#pop-ex-say') && data.example) {
    const speakOpts = pair ? { role: 'target', pair } : 'target';
    $('#pop-ex-say').addEventListener('click', () => speak(data.example, speakOpts));
  }

  renderEntryActions(data, {
    ...ctx,
    onDeepLookup: () => lookupWord(word, sentence, slug, anchor, savedTerm, { deep: true, onSaved, pair, contextRuns, fallbackEntry: data }),
    onExplain: () => explainPassage(data.display || word, sentence, anchor, { slug, pair }),
  });
  placePopover(pop, anchor);
  restorePopoverFocus(pop, focusWasInPopover, activeId);
  if (!provisional && !quiet) {
    announce(data.gloss ? `${data.lemma || word}: ${data.gloss}` : `Lookup ready for ${data.lemma || word}`);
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
    diagScope: 'lookup-explain',
    diagMessage: 'Passage explanation stream failed',
    diagMeta: {
      ...(slug ? { slug } : {}),
      ...(pairId ? { pair: pairId } : {}),
    },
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
