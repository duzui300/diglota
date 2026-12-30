import { $, $$ } from '../../lib/dom.js';
import { restoreFocus } from '../../lib/focus.js';

export function captureLibraryFocus(view) {
  if (typeof document === 'undefined' || !view) return null;
  const active = document.activeElement;
  if (!active || active === view || !view.contains(active)) return null;
  const state = {
    id: active.id || '',
    selectionStart: null,
    selectionEnd: null,
    cardSlug: '',
    cardControl: '',
    filterKey: '',
    worthLemma: '',
    starterPreset: '',
    emptyShareFallback: false,
    switchStarterPair: '',
  };
  if (active.id === 'library-search' && typeof active.selectionStart === 'number') {
    state.selectionStart = active.selectionStart;
    state.selectionEnd = active.selectionEnd;
  }
  const card = typeof active.closest === 'function' ? active.closest('.card[data-slug]') : null;
  if (card) {
    state.cardSlug = card.dataset.slug || '';
    if (active.classList?.contains('card-open')) {
      state.cardControl = '.card-open';
    } else if (active.hasAttribute?.('data-remove-lesson')) {
      state.cardControl = '[data-remove-lesson]';
    }
  }
  if (active.dataset?.filter) state.filterKey = active.dataset.filter;
  if (active.dataset?.worth) state.worthLemma = active.dataset.worth;
  if (active.dataset?.starterPreset) state.starterPreset = active.dataset.starterPreset;
  if (active.dataset?.emptyShareFallback || active.hasAttribute?.('data-empty-share-fallback')) {
    state.emptyShareFallback = true;
  }
  if (active.dataset?.switchStarterPair) state.switchStarterPair = active.dataset.switchStarterPair;
  return state;
}

export function findCardBySlug(view, slug) {
  if (!view || !slug) return null;
  return $$('.card[data-slug]', view).find((el) => el.dataset.slug === slug) || null;
}

export function focusEmptyHeadingOrView(view) {
  const heading = $('.empty h1, .empty h2', view);
  if (heading) {
    if (!heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1');
    restoreFocus(heading, view);
    return;
  }
  restoreFocus(view, view);
}

function resolveSavedFocusTarget(view, savedFocus) {
  if (savedFocus.id) {
    const byId = typeof document !== 'undefined' ? document.getElementById(savedFocus.id) : null;
    if (byId && view.contains(byId)) return byId;
  }
  if (savedFocus.cardSlug) {
    const card = findCardBySlug(view, savedFocus.cardSlug);
    if (card) {
      return (savedFocus.cardControl ? $(savedFocus.cardControl, card) : null) || $('.card-open', card);
    }
  }
  if (savedFocus.filterKey) {
    return $$('[data-filter]', view).find((el) => el.dataset.filter === savedFocus.filterKey) || null;
  }
  if (savedFocus.worthLemma) {
    return $$('[data-worth]', view).find((el) => el.dataset.worth === savedFocus.worthLemma) || null;
  }
  if (savedFocus.starterPreset) {
    return $$('[data-starter-preset]', view).find((el) => el.dataset.starterPreset === savedFocus.starterPreset) || null;
  }
  if (savedFocus.emptyShareFallback) {
    return $('[data-empty-share-fallback]', view) || null;
  }
  if (savedFocus.switchStarterPair) {
    return $$('[data-switch-starter-pair]', view).find((el) => el.dataset.switchStarterPair === savedFocus.switchStarterPair)
      || $('[data-switch-starter-pair]', view)
      || null;
  }
  return null;
}

function restoreFocusTargetSlugs(view, focusTarget) {
  const slugs = Array.isArray(focusTarget.slugs) ? focusTarget.slugs : [];
  for (const slug of slugs) {
    const card = findCardBySlug(view, slug);
    const openLink = card ? $('.card-open', card) : null;
    if (openLink) {
      restoreFocus(openLink, view);
      return;
    }
  }
  const searchEl = $('#library-search', view);
  if (searchEl) {
    restoreFocus(searchEl, view);
    return;
  }
  focusEmptyHeadingOrView(view);
}

export function restoreLibraryFocus(view, savedFocus, focusTarget) {
  if (!view) return;
  if (focusTarget) {
    restoreFocusTargetSlugs(view, focusTarget);
    return;
  }
  if (!savedFocus) return;

  const target = resolveSavedFocusTarget(view, savedFocus);
  if (target) {
    restoreFocus(target, view);
    if (
      target.id === 'library-search'
      && savedFocus.selectionStart !== null
      && typeof target.setSelectionRange === 'function'
    ) {
      try {
        target.setSelectionRange(savedFocus.selectionStart, savedFocus.selectionEnd);
      } catch {}
    }
    return;
  }
  const fallbackSearch = $('#library-search', view);
  if (fallbackSearch) {
    restoreFocus(fallbackSearch, view);
    return;
  }
  focusEmptyHeadingOrView(view);
}
