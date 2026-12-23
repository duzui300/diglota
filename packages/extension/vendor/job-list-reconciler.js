/**
 * Incremental DOM reconciler for job cards with focus preservation,
 * <details class="job-details"> open-state retention, HTML cache diffing,
 * and optional in-place active-card patching.
 *
 * Shared by the web UI (components/jobs.js) and the browser extension popup.
 */

const JOB_CONTROL_SELECTOR = [
  '[data-job-open]',
  '[data-job-retry]',
  '[data-job-paste]',
  '[data-job-cancel]',
  '[data-job-dismiss]',
  '.job-details summary',
].join(', ');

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
  if (!el || typeof el.focus !== 'function' || el.disabled || el.hidden) return false;
  try {
    el.focus({ preventScroll: true });
  } catch {
    el.focus();
  }
  return true;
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
  let selector = null;
  if (active.dataset?.jobCancel) selector = '[data-job-cancel]';
  else if (active.dataset?.jobDismiss) selector = '[data-job-dismiss]';
  else if (active.dataset?.jobOpen) selector = '[data-job-open]';
  else if (active.dataset?.jobRetry) selector = '[data-job-retry]';
  else if (active.dataset?.jobPaste) selector = '[data-job-paste]';
  else if (String(active.tagName || '').toLowerCase() === 'summary') selector = '.job-details summary';
  return { jobId, selector, cardIndex };
}

export function restoreFocusedJobControl(container, focusInfo, fallbackFocus = null) {
  if (!focusInfo || !container) return;
  const cards = Array.from(container.children || []).filter((el) => el.dataset?.jobId);
  const targetCard = cards.find((el) => el.dataset?.jobId === focusInfo.jobId);
  if (targetCard) {
    if (focusInfo.selector && typeof targetCard.querySelector === 'function') {
      const exact = targetCard.querySelector(focusInfo.selector);
      if (focusElement(exact)) return;
    }
    if (typeof targetCard.querySelector === 'function') {
      const replacement = targetCard.querySelector(JOB_CONTROL_SELECTOR);
      if (focusElement(replacement)) return;
    }
  }
  if (cards.length) {
    const idx = Math.min(focusInfo.cardIndex ?? 0, cards.length - 1);
    const ordered = [cards[idx], ...cards.filter((_, i) => i !== idx)];
    for (const candidateCard of ordered) {
      if (typeof candidateCard?.querySelector === 'function') {
        const control = candidateCard.querySelector(JOB_CONTROL_SELECTOR);
        if (focusElement(control)) return;
      }
    }
  }
  const fallback = typeof fallbackFocus === 'function' ? fallbackFocus() : fallbackFocus;
  focusElement(fallback);
}

export function reconcileJobCards(
  container,
  entries,
  {
    emptyHtml = '',
    emptySelector = '[data-activity-empty="1"]',
    fallbackFocus = null,
    patchActiveCard = null,
    doc = typeof document !== 'undefined' ? document : null,
  } = {},
) {
  if (!container) return;

  const cache = getCardHtmlCache(container);
  const focusInfo = captureFocusedJobControl(container, { doc });

  if (!entries.length) {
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
    } else if (typeof container.replaceChildren === 'function') {
      container.replaceChildren();
    } else {
      container.innerHTML = '';
    }
    if (focusInfo && (!doc || !container.contains(doc.activeElement))) {
      restoreFocusedJobControl(container, focusInfo, fallbackFocus);
    }
    return;
  }

  if (!doc || typeof doc.createElement !== 'function') {
    container.innerHTML = entries.map((entry) => entry.html).join('');
    return;
  }

  const existingById = new Map();
  for (const child of Array.from(container.children || [])) {
    const id = child.dataset?.jobId;
    if (id) {
      existingById.set(id, child);
    } else {
      child.remove();
    }
  }

  const nextIds = new Set(entries.map((entry) => entry.id));
  for (const [id, node] of existingById.entries()) {
    if (!nextIds.has(id)) {
      node.remove();
      cache.delete(id);
    }
  }

  entries.forEach((entry, index) => {
    const { id, html, job } = entry;
    let cardNode = existingById.get(id);
    const cachedHtml = cache.get(id);

    if (cardNode && typeof patchActiveCard === 'function' && patchActiveCard(cardNode, job)) {
      cache.set(id, html);
    } else if (!cardNode || cachedHtml !== html) {
      const wasDetailsOpen = Boolean(
        cardNode
        && typeof cardNode.querySelector === 'function'
        && cardNode.querySelector('.job-details')?.open,
      );
      const wrapper = doc.createElement('div');
      wrapper.innerHTML = html;
      const nextNode = wrapper.firstElementChild;
      if (nextNode) {
        if (wasDetailsOpen && typeof nextNode.querySelector === 'function') {
          const nextDetails = nextNode.querySelector('.job-details');
          if (nextDetails) nextDetails.open = true;
        }
        if (cardNode && cardNode.parentNode === container) {
          container.replaceChild(nextNode, cardNode);
        } else {
          container.appendChild(nextNode);
        }
        cardNode = nextNode;
        cache.set(id, html);
      }
    }

    if (cardNode) {
      const currentAtIndex = container.children[index];
      if (currentAtIndex !== cardNode) {
        container.insertBefore(cardNode, currentAtIndex || null);
      }
    }
  });

  if (focusInfo && (!doc || !container.contains(doc.activeElement))) {
    restoreFocusedJobControl(container, focusInfo, fallbackFocus);
  }
}
