import { $, $$, scrollIntoViewRespectingMotion } from '../../lib/dom.js';
import { toast } from '../../lib/toast.js';
import { stopReading } from '../../lib/speech.js';
import { articleSections } from './prose-renderer.js';

export function invalidateSectionOffsets(readerState) {
  if (readerState) readerState.sectionsDirty = true;
}

export function refreshSectionOffsets(readerState, scrollY) {
  if (!readerState || !readerState.sectionEntries || !readerState.sectionsDirty) return;
  for (const entry of readerState.sectionEntries) {
    if (entry.node && entry.node.isConnected !== false) {
      entry.top = entry.node.getBoundingClientRect().top + scrollY;
    } else {
      entry.top = Infinity;
    }
  }
  readerState.sectionsDirty = false;
}

export function findCurrentSectionIndex(entries, threshold) {
  let lo = 0;
  let hi = entries.length - 1;
  let match = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (entries[mid].top <= threshold) {
      match = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return match >= 0 ? entries[match].index : -1;
}

export function applyCurrentSection(readerState, nextIndex) {
  if (!readerState || !readerState.tocLinkByIndex) return;
  if (readerState.currentSectionIndex === nextIndex) return;
  const prevLink = readerState.tocLinkByIndex.get(readerState.currentSectionIndex);
  if (prevLink) {
    prevLink.classList.remove('current');
    prevLink.removeAttribute?.('aria-current');
  }
  const nextLink = readerState.tocLinkByIndex.get(nextIndex);
  if (nextLink) {
    nextLink.classList.add('current');
    nextLink.setAttribute?.('aria-current', 'location');
  }
  readerState.currentSectionIndex = nextIndex;
}

export function markCurrentSection(readerState) {
  if (!readerState || !readerState.sectionEntries || !readerState.sectionEntries.length) return;
  const scrollY = window.scrollY || 0;
  refreshSectionOffsets(readerState, scrollY);
  const nextIndex = findCurrentSectionIndex(readerState.sectionEntries, scrollY + 120);
  applyCurrentSection(readerState, nextIndex);
}

export function wireToc(article, readerState) {
  const links = $$('#toc .toc-link');
  if (!links.length) return;

  links.forEach((link) => link.addEventListener('click', (event) => {
    event.preventDefault();
    const target = document.getElementById(`sec-${link.dataset.goto}`);
    if (!target) return;
    stopReading({ announceStatus: false });
    scrollIntoViewRespectingMotion(target, { behavior: 'smooth', block: 'start' });
    if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
    try {
      target.focus({ preventScroll: true });
    } catch {
      target.focus();
    }
  }));

  const sections = articleSections(article);
  const sectionEntries = sections.map((section) => ({
    index: section.index,
    node: document.getElementById(`sec-${section.index}`),
    top: Infinity,
  }));
  const tocLinkByIndex = new Map(links.map((link) => [Number(link.dataset.goto), link]));

  readerState.sections = sections;
  readerState.tocLinks = links;
  readerState.sectionEntries = sectionEntries;
  readerState.tocLinkByIndex = tocLinkByIndex;
  readerState.sectionsDirty = true;
  readerState.currentSectionIndex = null;

  const onResize = () => invalidateSectionOffsets(readerState);
  window.addEventListener('resize', onResize, { passive: true });
  let proseObserver = null;
  const prose = $('#prose');
  if (typeof ResizeObserver !== 'undefined' && prose) {
    proseObserver = new ResizeObserver(onResize);
    proseObserver.observe(prose);
  }
  readerState.tocCleanup = () => {
    window.removeEventListener('resize', onResize);
    if (proseObserver) {
      try { proseObserver.disconnect(); } catch {}
      proseObserver = null;
    }
  };

  markCurrentSection(readerState);
}

export function computeScrollPosition(preRead = null) {
  let rect = preRead && preRead.rect ? preRead.rect : null;
  let height = preRead && typeof preRead.height === 'number' ? preRead.height : null;
  const viewportHeight = preRead && typeof preRead.viewportHeight === 'number'
    ? preRead.viewportHeight
    : window.innerHeight;
  if (!rect || height === null) {
    const prose = $('#prose');
    if (!prose) return null;
    rect = prose.getBoundingClientRect();
    height = prose.offsetHeight;
  }
  if (height <= 0) return 0;
  const scrollableSpan = height - viewportHeight * 0.5;
  if (scrollableSpan > 0) {
    const seen = Math.min(Math.max(-rect.top + viewportHeight * 0.4, 0), scrollableSpan);
    return Math.min(Math.max(seen / scrollableSpan, 0), 1);
  }
  const visible = viewportHeight - rect.top;
  return Math.min(Math.max(visible / height, 0), 1);
}

export function readProgressMetrics(preRead = null) {
  const pos = computeScrollPosition(preRead);
  if (pos === null) return null;
  const pct = Math.max(0, Math.min(100, Math.round(pos * 100)));
  return { pct, pos };
}

export function writeProgressMetrics(readerState, metrics) {
  if (!metrics) return;
  const { pct, pos } = metrics;
  if (!readerState || readerState.lastProgressPct !== pct) {
    if (readerState) readerState.lastProgressPct = pct;
    const fill = $('#reader-progress-fill');
    if (fill) fill.style.width = `${pct}%`;
    const bar = $('.reader-progress');
    if (bar) bar.setAttribute('aria-valuenow', String(pct));
  }
  if (readerState && pos !== null && readerState.scrollRestored) {
    readerState.lastPosition = pos;
  }
}

export function updateProgressBar(readerState) {
  writeProgressMetrics(readerState, readProgressMetrics());
}

export function restoreScroll(readerState, position) {
  if (!position || position < 0.02) {
    if (readerState) readerState.scrollRestored = true;
    return;
  }
  requestAnimationFrame(() => {
    const prose = $('#prose');
    if (!prose) return;
    const scrollableSpan = Math.max(prose.offsetHeight - window.innerHeight * 0.5, 0);
    const target = prose.offsetTop + position * scrollableSpan - window.innerHeight * 0.4;
    window.scrollTo({ top: Math.max(target, 0), behavior: 'instant' in window ? 'instant' : 'auto' });
    if (readerState) {
      readerState.scrollRestored = true;
      readerState.lastPosition = position;
    }
    updateProgressBar(readerState);
    if (position >= 0.08) toast('Resumed where you left off');
  });
}

export function createScrollController({ getReaderState, slug, onAutoSave }) {
  let lastSaved = 0;
  let scrollRafId = null;
  let scrollUsingRaf = false;

  const cancelScrollFrame = () => {
    if (scrollRafId === null) return;
    const id = scrollRafId;
    const wasRaf = scrollUsingRaf;
    scrollRafId = null;
    scrollUsingRaf = false;
    if (wasRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(id);
    } else {
      clearTimeout(id);
    }
  };

  const cleanupToc = () => {
    const state = getReaderState();
    if (state && typeof state.tocCleanup === 'function') {
      state.tocCleanup();
      state.tocCleanup = null;
    }
  };

  const flushScrollFrame = () => {
    scrollRafId = null;
    scrollUsingRaf = false;
    const state = getReaderState();
    // Read phase: gather all layout geometry before mutating the DOM.
    const metrics = readProgressMetrics();
    let nextSectionIndex = null;
    if (state && state.sectionEntries && state.sectionEntries.length) {
      const scrollY = window.scrollY || 0;
      refreshSectionOffsets(state, scrollY);
      nextSectionIndex = findCurrentSectionIndex(state.sectionEntries, scrollY + 120);
    }
    // Write phase: update progress bar and active TOC link only when changed.
    writeProgressMetrics(state, metrics);
    if (nextSectionIndex !== null) {
      applyCurrentSection(state, nextSectionIndex);
    }
    const now = Date.now();
    if (now - lastSaved > 6000 && state && Math.round((now - state.startedAt) / 1000) >= 3) {
      lastSaved = now;
      onAutoSave(slug, false);
    }
  };

  const onScroll = () => {
    if (scrollRafId !== null) return;
    if (typeof requestAnimationFrame === 'function') {
      scrollUsingRaf = true;
      scrollRafId = requestAnimationFrame(flushScrollFrame);
    } else {
      scrollUsingRaf = false;
      scrollRafId = setTimeout(flushScrollFrame, 16);
    }
  };

  return { onScroll, cancelScrollFrame, cleanupToc };
}
