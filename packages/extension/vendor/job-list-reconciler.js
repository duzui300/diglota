/**
 * Incremental DOM reconciler for job cards with focus preservation,
 * <details class="job-details"> open-state retention, HTML cache diffing,
 * and optional in-place active-card patching.
 *
 * Shared by the web UI (components/jobs.js) and the browser extension popup.
 */

const JOB_CONTROL_DESCRIPTORS = [
  { selector: '[data-job-open]', matches: (el) => Boolean(el?.dataset?.jobOpen) },
  { selector: '[data-job-retry]', matches: (el) => Boolean(el?.dataset?.jobRetry) },
  { selector: '[data-job-paste]', matches: (el) => Boolean(el?.dataset?.jobPaste) },
  { selector: '[data-job-cancel]', matches: (el) => Boolean(el?.dataset?.jobCancel) },
  { selector: '[data-job-dismiss]', matches: (el) => Boolean(el?.dataset?.jobDismiss) },
  { selector: '.job-details summary', matches: (el) => String(el?.tagName || '').toLowerCase() === 'summary' },
];

const JOB_CONTROL_SELECTOR = JOB_CONTROL_DESCRIPTORS.map((item) => item.selector).join(', ');

const containerCardHtmlCache = new WeakMap();

function getCardHtmlCache(container) {
  let cache = containerCardHtmlCache.get(container);
  if (!cache) {
    cache = new Map();
    containerCardHtmlCache.set(container, cache);
  }
  return cache;
}

export function clearJobCardCache(container) {
  if (!container) return;
  const cache = containerCardHtmlCache.get(container);
  if (cache) cache.clear();
}

function focusElement(el) {
  if (
    !el
    || typeof el.focus !== 'function'
    || el.disabled
    || el.hidden
    || (typeof el.getAttribute === 'function' && el.getAttribute('aria-disabled') === 'true')
  ) {
    return false;
  }
  try {
    el.focus({ preventScroll: true });
  } catch {
    el.focus();
  }
  return true;
}

function matchJobControlSelector(el) {
  const descriptor = JOB_CONTROL_DESCRIPTORS.find((item) => item.matches(el));
  return descriptor ? descriptor.selector : null;
}

export function captureFocusedJobControl(container, { doc = typeof document !== 'undefined' ? document : null } = {}) {
  if (!doc || !container || typeof container.contains !== 'function') return null;
  const active = doc.activeElement;
  if (!active || !container.contains(active)) return null;
  const card = typeof active.closest === 'function' ? active.closest('[data-job-id]') : null;
  if (!card) return null;
  const jobId = card.dataset?.jobId || '';
  if (!jobId) return null;
  const cards = Array.from(container.children || []).filter((el) => el.dataset?.jobId);
  const cardIndex = Math.max(0, cards.indexOf(card));
  return { jobId, selector: matchJobControlSelector(active), cardIndex };
}

export function restoreFocusedJobControl(container, focusInfo, fallbackFocus = null) {
  if (!focusInfo || !container) return;
  const cards = Array.from(container.children || []).filter((el) => el.dataset?.jobId);
  const targetCard = cards.find((el) => el.dataset?.jobId === focusInfo.jobId);
  if (targetCard && typeof targetCard.querySelector === 'function') {
    if (focusInfo.selector && focusElement(targetCard.querySelector(focusInfo.selector))) return;
    if (focusElement(targetCard.querySelector(JOB_CONTROL_SELECTOR))) return;
  }
  if (cards.length) {
    const idx = Math.min(focusInfo.cardIndex ?? 0, cards.length - 1);
    const ordered = [cards[idx], ...cards.filter((_, i) => i !== idx)];
    for (const candidateCard of ordered) {
      if (typeof candidateCard?.querySelector === 'function'
        && focusElement(candidateCard.querySelector(JOB_CONTROL_SELECTOR))) {
        return;
      }
    }
  }
  const fallback = typeof fallbackFocus === 'function' ? fallbackFocus() : fallbackFocus;
  focusElement(fallback);
}

function reconcileEmptyState(container, { emptyHtml, emptySelector, cache }) {
  cache.clear();
  if (emptyHtml) {
    const hasEmpty = Boolean(
      emptySelector
      && typeof container.querySelector === 'function'
      && container.querySelector(emptySelector)
      && (container.children || []).length === 1,
    );
    if (!hasEmpty) {
      container.innerHTML = emptyHtml;
    }
    return;
  }
  if (typeof container.replaceChildren === 'function') {
    container.replaceChildren();
  } else {
    container.innerHTML = '';
  }
}

function collectAndPruneExistingCards(container, nextIds, cache) {
  const existingById = new Map();
  for (const child of Array.from(container.children || [])) {
    const id = child.dataset?.jobId;
    if (!id) {
      child.remove();
      continue;
    }
    if (!nextIds.has(id)) {
      child.remove();
      cache.delete(id);
      continue;
    }
    existingById.set(id, child);
  }
  return existingById;
}

function parseCardNode(doc, html) {
  const wrapper = doc.createElement('div');
  wrapper.innerHTML = html;
  return wrapper.firstElementChild || null;
}

function preserveDetailsOpenState(oldNode, nextNode) {
  const wasDetailsOpen = Boolean(
    oldNode
    && typeof oldNode.querySelector === 'function'
    && oldNode.querySelector('.job-details')?.open,
  );
  if (!wasDetailsOpen || typeof nextNode.querySelector !== 'function') return;
  const nextDetails = nextNode.querySelector('.job-details');
  if (nextDetails) nextDetails.open = true;
}

function reconcileSingleCard(container, entry, existingById, cache, { doc, patchActiveCard }) {
  const { id, html, job } = entry;
  const cardNode = existingById.get(id);
  const cachedHtml = cache.get(id);

  if (cardNode && typeof patchActiveCard === 'function' && patchActiveCard(cardNode, job)) {
    cache.set(id, html);
    return cardNode;
  }
  if (cardNode && cachedHtml === html) {
    return cardNode;
  }

  const nextNode = parseCardNode(doc, html);
  if (!nextNode) return cardNode || null;

  preserveDetailsOpenState(cardNode, nextNode);
  if (cardNode && cardNode.parentNode === container) {
    container.replaceChild(nextNode, cardNode);
  } else {
    container.appendChild(nextNode);
  }
  cache.set(id, html);
  return nextNode;
}

function ensureCardPosition(container, cardNode, index) {
  if (!cardNode) return;
  const currentAtIndex = container.children[index];
  if (currentAtIndex !== cardNode) {
    container.insertBefore(cardNode, currentAtIndex || null);
  }
}

function restoreFocusIfLost(container, focusInfo, fallbackFocus, doc) {
  if (focusInfo && (!doc || !container.contains(doc.activeElement))) {
    restoreFocusedJobControl(container, focusInfo, fallbackFocus);
  }
}

export function reconcileJobCards(
  container,
  entries,
  {
    emptyHtml = '',
    emptySelector = '[data-activity-empty="1"]',
    fallbackFocus = null,
    focusInfo = null,
    patchActiveCard = null,
    doc = typeof document !== 'undefined' ? document : null,
  } = {},
) {
  if (!container) return;

  const cache = getCardHtmlCache(container);
  const resolvedFocusInfo = focusInfo || captureFocusedJobControl(container, { doc });

  if (!entries.length) {
    reconcileEmptyState(container, { emptyHtml, emptySelector, cache });
    restoreFocusIfLost(container, resolvedFocusInfo, fallbackFocus, doc);
    return;
  }

  if (!doc || typeof doc.createElement !== 'function') {
    container.innerHTML = entries.map((entry) => entry.html).join('');
    return;
  }

  const nextIds = new Set(entries.map((entry) => entry.id));
  const existingById = collectAndPruneExistingCards(container, nextIds, cache);

  entries.forEach((entry, index) => {
    const cardNode = reconcileSingleCard(container, entry, existingById, cache, { doc, patchActiveCard });
    ensureCardPosition(container, cardNode, index);
  });

  restoreFocusIfLost(container, resolvedFocusInfo, fallbackFocus, doc);
}
