import { extractSelectionBilingual } from '../lib/bilingual-runs.js';
import { $, $$, announce, escapeHtml, extractPlainText } from '../lib/dom.js';
import { restoreFocus, saveFocus } from '../lib/focus.js';
import { mdBlock } from '../lib/markdown.js';
import { speak, speakBilingualText } from '../lib/speech.js';
import { baseName, baseTextAttrs, minWordLength, selectionTarget, targetName, targetTextAttrs } from '../lib/language.js';
import {
  currentHeaderHeight,
  placePopover,
  runPopoverStream,
  setLookupPanel,
  showLookupPanel,
} from './popover-shell.js';

let selectionBarBound = false;
let interactingWithSelectionBar = false;
let selectionBarTimer = null;
let pointerReleaseTimer = null;
let scrollRafId = null;
let cachedSelectionText = '';
let cachedSelectionRuns = [];
let cachedSelectionSentence = '';
let cachedSelectionRect = null;
let selectionSlug = null;
let selectionPair = null;
let selectionBarPreviousFocus = null;

function isUsablePreviousFocus(el, bar) {
  if (!el) return false;
  if (typeof document !== 'undefined' && (el === document.body || el === document.documentElement)) {
    return false;
  }
  if (bar && typeof bar.contains === 'function' && bar.contains(el)) {
    return false;
  }
  return true;
}

export function resolveSelectionTranslateTarget(text, runs, pair = undefined) {
  if (Array.isArray(runs) && runs.length) {
    let targetChars = 0;
    let baseChars = 0;
    for (const run of runs) {
      const len = String(run?.text || '').replace(/\s+/g, '').length;
      if (!len) continue;
      if (run.role === 'target') targetChars += len;
      else if (run.role === 'base') baseChars += len;
    }
    if (targetChars > 0 || baseChars > 0) {
      return targetChars >= baseChars ? baseName(pair) : targetName(pair);
    }
  }
  return selectionTarget(text, pair);
}

export function captureSelectionSentence(selection) {
  if (!selection) return '';
  let node = null;
  if (typeof selection.rangeCount === 'number' && selection.rangeCount > 0 && typeof selection.getRangeAt === 'function') {
    try {
      node = selection.getRangeAt(0)?.commonAncestorContainer || null;
    } catch {}
  }
  node = node || selection.anchorNode || selection.focusNode || null;
  if (!node) return '';
  const el = node.nodeType === 1 ? node : node.parentElement;
  const sentEl = el && typeof el.closest === 'function' ? el.closest('.sent') : null;
  if (!sentEl) return '';
  return extractPlainText(sentEl);
}

export async function streamSelectionExplain(text, anchor, options = {}) {
  const slug = options?.slug ?? selectionSlug;
  const optPair = options?.pair ?? selectionPair;
  const pairId = typeof optPair === 'string' ? optPair : (optPair?.id || null);
  const sentence = String(options?.sentence || '').trim() || text;
  const reqBody = { text, sentence, question: null };
  if (slug) reqBody.slug = slug;
  if (pairId) reqBody.pair = pairId;
  showLookupPanel(text, anchor, 'Explaining grammar…');
  const explainAttrs = baseTextAttrs(optPair && typeof optPair === 'object' ? optPair : undefined);
  let rendered = false;
  await runPopoverStream({
    url: '/api/explain/stream',
    body: reqBody,
    anchor,
    diagScope: 'selection-explain',
    diagMessage: 'Selection grammar explanation stream failed',
    diagMeta: {
      ...(slug ? { slug } : {}),
      ...(pairId ? { pair: pairId } : {}),
    },
    onFrame(acc) {
      if (!rendered) {
        rendered = true;
        $('#pop-sub').textContent = 'grammar';
        $('#pop-body').innerHTML = `<div class="explanation" id="pop-stream-out" ${explainAttrs}></div>`;
      }
      const out = $('#pop-stream-out');
      if (out) out.innerHTML = mdBlock(acc, optPair);
    },
    onFinish(payload, acc) {
      const finalText = (payload && typeof payload.explanation === 'string' && payload.explanation) || acc;
      setLookupPanel(text, 'grammar', `<div class="explanation" ${explainAttrs}>${mdBlock(finalText, optPair)}</div>`);
      announce('Grammar explanation ready.');
    },
    onFail(err) {
      setLookupPanel(text, '', `<div class="muted small">${escapeHtml(err.message)}</div>`);
      announce(`Explanation failed: ${err.message}`, { politeness: 'assertive' });
    },
  });
}

export async function streamSelectionTranslate(text, target, anchor, pair = null, slug = null) {
  const p = pair || selectionPair || undefined;
  const resolvedSlug = slug ?? selectionSlug;
  const pairId = typeof p === 'string' ? p : (p?.id || null);
  const base = baseName(p);
  const otherLang = target.toLowerCase() === base.toLowerCase() ? targetName(p) : base;
  showLookupPanel(text, anchor, `Translating into ${target}…`);
  $('#pop-sub').textContent = `into ${target}`;
  const actions = $('#pop-actions');
  if (actions) {
    actions.innerHTML = `<button type="button" class="btn sm ghost" id="pop-swap-dir">Switch to ${escapeHtml(otherLang)}</button>`;
    $('#pop-swap-dir')?.addEventListener('click', () => streamSelectionTranslate(text, otherLang, anchor, p, resolvedSlug));
  }
  placePopover($('#popover'), anchor);

  const reqBody = { text, target };
  if (resolvedSlug) reqBody.slug = resolvedSlug;
  if (pairId) reqBody.pair = pairId;

  const pairObj = p && typeof p === 'object' ? p : undefined;
  const transAttrs = target.toLowerCase() === base.toLowerCase() ? baseTextAttrs(pairObj) : targetTextAttrs(pairObj);
  let rendered = false;
  await runPopoverStream({
    url: '/api/translate/stream',
    body: reqBody,
    anchor,
    diagScope: 'selection-translate',
    diagMessage: 'Selection translation stream failed',
    diagMeta: {
      ...(resolvedSlug ? { slug: resolvedSlug } : {}),
      ...(pairId ? { pair: pairId } : {}),
      target,
    },
    onFrame(acc) {
      if (!rendered) {
        rendered = true;
        $('#pop-body').innerHTML = `<div class="gloss-big" id="pop-trans-out" ${transAttrs}></div>
          <div class="small muted" style="margin-top:6px">translated into ${escapeHtml(target)}</div>`;
      }
      const out = $('#pop-trans-out');
      if (out) out.textContent = acc;
    },
    onFinish(payload, acc) {
      const finalText = (payload && typeof payload.translation === 'string') ? payload.translation : acc;
      setLookupPanel(
        text,
        `into ${target}`,
        `<div class="gloss-big" ${transAttrs}>${escapeHtml(finalText)}</div>
         <div class="small muted" style="margin-top:6px">translated into ${escapeHtml(target)}</div>`,
      );
      announce(`Translation into ${target} ready.`);
    },
    onFail(err) {
      setLookupPanel(text, '', `<div class="muted small">${escapeHtml(err.message)}</div>`);
      announce(`Translation failed: ${err.message}`, { politeness: 'assertive' });
    },
  });
}

export function hideSelectionBar({ restoreFocus: shouldRestoreFocus = false } = {}) {
  clearTimeout(selectionBarTimer);
  selectionBarTimer = null;
  clearTimeout(pointerReleaseTimer);
  pointerReleaseTimer = null;
  if (scrollRafId !== null && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(scrollRafId);
  }
  scrollRafId = null;
  const bar = $('#selection-bar');
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  const focusWasInBar = Boolean(bar && active && typeof bar.contains === 'function' && bar.contains(active));
  const savedEl = selectionBarPreviousFocus;
  selectionBarPreviousFocus = null;
  if (bar) bar.hidden = true;
  cachedSelectionText = '';
  cachedSelectionRuns = [];
  cachedSelectionSentence = '';
  cachedSelectionRect = null;
  interactingWithSelectionBar = false;
  if (shouldRestoreFocus && focusWasInBar) {
    restoreFocus(savedEl, $('#prose'));
  }
}

export function focusSelectionBar() {
  const bar = $('#selection-bar');
  if (!bar || bar.hidden) return false;
  const firstBtn = $('button:not([disabled])', bar);
  if (!firstBtn) return false;
  const active = saveFocus();
  if (isUsablePreviousFocus(active, bar)) {
    selectionBarPreviousFocus = active;
  }
  interactingWithSelectionBar = true;
  firstBtn.focus();
  return true;
}

function captureSelectionRect() {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
  const r = selection.getRangeAt(0).getBoundingClientRect();
  if (!r.width && !r.height) return null;
  return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height };
}

function hideIfUnfocused(bar) {
  if (!bar.hidden && bar.contains(document.activeElement)) return;
  hideSelectionBar();
}

function effectiveHeaderBottom() {
  return currentHeaderHeight();
}

function positionSelectionBar(bar, rect) {
  if (!bar || !rect) return;
  const width = bar.offsetWidth || 220;
  const height = bar.offsetHeight || 36;
  const topbarH = effectiveHeaderBottom();
  const left = Math.max(window.scrollX + 12, Math.min(
    rect.left + window.scrollX + rect.width / 2 - width / 2,
    window.scrollX + window.innerWidth - width - 12,
  ));
  let top = rect.top + window.scrollY - height - 8;
  if (rect.top - height - 8 < topbarH + 4) {
    top = rect.bottom + window.scrollY + 8;
  }
  bar.style.left = `${Math.round(left)}px`;
  bar.style.top = `${Math.round(top)}px`;
}

function showSelectionBar() {
  const bar = $('#selection-bar');
  if (!bar) return;
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed) { hideIfUnfocused(bar); return; }
  const extracted = extractSelectionBilingual(selection, { pair: selectionPair || undefined });
  const text = extracted.text;
  const prose = $('#prose');
  const inProse = Boolean(
    prose && selection.anchorNode && selection.focusNode
    && prose.contains(selection.anchorNode) && prose.contains(selection.focusNode),
  );
  if (!text || text.length < minWordLength(selectionPair || undefined) || !inProse) { hideIfUnfocused(bar); return; }
  const rect = captureSelectionRect();
  if (!rect) { hideIfUnfocused(bar); return; }

  cachedSelectionText = text;
  cachedSelectionRuns = extracted.runs;
  cachedSelectionSentence = captureSelectionSentence(selection);
  cachedSelectionRect = rect;
  bar.hidden = false;
  positionSelectionBar(bar, rect);
}

function beginBarInteraction() {
  interactingWithSelectionBar = true;
  clearTimeout(selectionBarTimer);
  selectionBarTimer = null;
  clearTimeout(pointerReleaseTimer);
  pointerReleaseTimer = null;
}

function schedulePointerReleaseReset() {
  clearTimeout(pointerReleaseTimer);
  pointerReleaseTimer = setTimeout(() => {
    pointerReleaseTimer = null;
    const bar = $('#selection-bar');
    if (bar && !bar.hidden && bar.contains(document.activeElement)) return;
    interactingWithSelectionBar = false;
    showSelectionBar();
  }, 120);
}

function updateSelectionBarOnScroll() {
  scrollRafId = null;
  const bar = $('#selection-bar');
  if (!bar || bar.hidden || interactingWithSelectionBar) return;
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed) {
    hideIfUnfocused(bar);
    return;
  }
  const rect = captureSelectionRect();
  if (!rect) {
    hideIfUnfocused(bar);
    return;
  }
  const headerBottom = effectiveHeaderBottom();
  if (rect.bottom <= headerBottom || rect.top >= window.innerHeight) {
    hideIfUnfocused(bar);
    return;
  }
  cachedSelectionRect = rect;
  positionSelectionBar(bar, rect);
}

function handleSelectionScroll() {
  const bar = $('#selection-bar');
  if (!bar || bar.hidden || interactingWithSelectionBar) return;
  if (scrollRafId !== null) return;
  if (typeof requestAnimationFrame === 'function') {
    scrollRafId = requestAnimationFrame(updateSelectionBarOnScroll);
  } else {
    updateSelectionBarOnScroll();
  }
}

function scheduleSelectionBar() {
  clearTimeout(selectionBarTimer);
  selectionBarTimer = setTimeout(() => {
    if (!interactingWithSelectionBar) showSelectionBar();
  }, 55);
}

function wireBarFocusAndKeys(bar) {
  bar.addEventListener('mousedown', beginBarInteraction);
  bar.addEventListener('pointerdown', beginBarInteraction);
  bar.addEventListener('touchstart', beginBarInteraction, { passive: true });
  bar.addEventListener('focusin', (event) => {
    const prev = event?.relatedTarget || null;
    if (isUsablePreviousFocus(prev, bar)) {
      selectionBarPreviousFocus = prev;
    }
    beginBarInteraction();
  });
  bar.addEventListener('focusout', (event) => {
    if (event.relatedTarget && bar.contains(event.relatedTarget)) return;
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
    const idx = buttons.indexOf(document.activeElement);
    if (!buttons.length || idx < 0) return;
    event.preventDefault();
    const delta = event.key === 'ArrowRight' ? 1 : -1;
    buttons[(idx + delta + buttons.length) % buttons.length].focus();
  });
}

export function wireSelectionBar(slug = null, pair = null) {
  selectionSlug = slug || null;
  selectionPair = pair || null;
  hideSelectionBar();
  if (selectionBarBound) return;
  selectionBarBound = true;

  const bar = $('#selection-bar');
  if (bar) wireBarFocusAndKeys(bar);

  $$('#selection-bar button').forEach((button) => {
    button.addEventListener('mousedown', (event) => {
      beginBarInteraction();
      event.preventDefault();
    });
    button.addEventListener('pointerdown', beginBarInteraction);
    button.addEventListener('touchstart', beginBarInteraction, { passive: true });
    button.addEventListener('click', async () => {
      const activeSelection = window.getSelection();
      const extracted = extractSelectionBilingual(activeSelection, { pair: selectionPair || undefined });
      const text = extracted.text || cachedSelectionText;
      const runs = extracted.text ? extracted.runs : cachedSelectionRuns;
      const sentence = captureSelectionSentence(activeSelection) || cachedSelectionSentence || text;
      const anchorRect = captureSelectionRect() || cachedSelectionRect;
      hideSelectionBar({ restoreFocus: true });
      if (!text) return;
      if (button.dataset.sel === 'speak') {
        if (runs.length) {
          speakBilingualText(text, { runs, pair: selectionPair || undefined });
        } else {
          speak(text, selectionPair ? { role: 'auto', pair: selectionPair } : 'auto');
        }
        return;
      }
      const anchor = anchorRect || $('#prose');
      if (button.dataset.sel === 'translate') {
        const targetLang = resolveSelectionTranslateTarget(text, runs, selectionPair || undefined);
        await streamSelectionTranslate(text, targetLang, anchor, selectionPair, selectionSlug);
      } else {
        await streamSelectionExplain(text, anchor, { slug: selectionSlug, pair: selectionPair, sentence });
      }
    });
  });

  document.addEventListener('mouseup', () => {
    if (interactingWithSelectionBar) {
      schedulePointerReleaseReset();
      return;
    }
    setTimeout(showSelectionBar, 0);
  });
  document.addEventListener('pointerup', () => {
    if (interactingWithSelectionBar) {
      schedulePointerReleaseReset();
      return;
    }
    scheduleSelectionBar();
  });
  document.addEventListener('touchend', () => {
    if (interactingWithSelectionBar) {
      schedulePointerReleaseReset();
      return;
    }
    scheduleSelectionBar();
  }, { passive: true });
  document.addEventListener('pointercancel', () => {
    clearTimeout(pointerReleaseTimer);
    pointerReleaseTimer = null;
    interactingWithSelectionBar = false;
    scheduleSelectionBar();
  });
  document.addEventListener('keyup', (event) => {
    if (event.shiftKey || event.key === 'Shift' || event.key.startsWith('Arrow')) scheduleSelectionBar();
  });
  document.addEventListener('selectionchange', () => {
    if (!interactingWithSelectionBar) scheduleSelectionBar();
  });
  document.addEventListener('scroll', handleSelectionScroll, { passive: true });
}
