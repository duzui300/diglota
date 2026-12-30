import { $, announce } from '../lib/dom.js';
import { logWarn } from '../lib/diag.js';
import { bindOverlayFocus, restoreFocus, saveFocus } from '../lib/focus.js';
import { createFrameScheduler, streamSse } from '../lib/sse.js';

export { createFrameScheduler };

let popoverAnchor = null;
let popoverPreviousFocus = null;
let dismissedAnchorOnMousedown = null;
let lookupController = null;
let activeStreamScheduler = null;

export function getPopoverAnchor() {
  return popoverAnchor;
}

export function preparePopoverOpen(anchor) {
  const pop = $('#popover');
  if (pop && pop.hidden) popoverPreviousFocus = saveFocus();
  popoverAnchor = anchor;
  return pop;
}

export function abortActiveStream() {
  if (activeStreamScheduler) { activeStreamScheduler.cancel(); activeStreamScheduler = null; }
  if (!lookupController) return;
  try { lookupController.abort(); } catch {}
  lookupController = null;
}

export function startStreamController() {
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

export function focusPopover(pop) {
  if (!pop || typeof pop.focus !== 'function') return;
  try { pop.focus({ preventScroll: true }); } catch { pop.focus(); }
}

export function setPopoverBusy(busy) {
  const body = $('#pop-body');
  if (body) body.setAttribute('aria-busy', busy ? 'true' : 'false');
}

export function restorePopoverFocus(pop, focusWasInPopover, activeId) {
  if (!focusWasInPopover || !pop) return;
  const current = typeof document !== 'undefined' ? document.activeElement : null;
  if (current && current !== pop && pop.contains(current) && (!activeId || current.id === activeId)) return;
  const target = activeId && typeof document !== 'undefined' ? document.getElementById(activeId) : null;
  restoreFocus(target && pop.contains(target) ? target : pop, pop);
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
  const pop = preparePopoverOpen(anchor);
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

export async function runPopoverStream({
  url,
  body,
  anchor,
  onFrame,
  onFinish,
  onFail,
  diagScope = 'popover',
  diagMessage = 'Popover stream failed',
  diagMeta = null,
}) {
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
    logWarn(diagScope, diagMessage, err, diagMeta);
    onFail(err);
  } finally {
    scheduler.cancel();
    if (activeStreamScheduler === scheduler) activeStreamScheduler = null;
  }
}
