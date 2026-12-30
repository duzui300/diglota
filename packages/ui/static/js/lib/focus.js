/**
 * Shared focus lifecycle helpers: focusable discovery, Tab trapping,
 * background inert management, and guarded focus save/restore.
 */

import { $, $$, isImeComposing } from './dom.js';

export const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'summary',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

export const OVERLAY_SELECTORS = ['#palette', '#modal', '#activity', '#popover', '#player-voices-popover'];

export function hasOpenOverlay(selectors = OVERLAY_SELECTORS) {
  if (typeof document === 'undefined') return false;
  for (const sel of selectors) {
    const el = $(sel);
    if (el && !el.hidden) return true;
  }
  return false;
}

export function bindOverlayFocus(container, { onEscape = null, dismissOnFocusOut = false, onDismiss = null } = {}) {
  if (!container || typeof container.addEventListener !== 'function') return () => {};
  const onKeydown = (event) => {
    if (container.hidden) return;
    if (event.key === 'Tab') {
      trapTab(event, container);
      return;
    }
    if (event.key === 'Escape' && !isImeComposing(event) && typeof onEscape === 'function') {
      onEscape(event);
    }
  };
  container.addEventListener('keydown', onKeydown);

  let onFocusOut = null;
  if (dismissOnFocusOut && typeof onDismiss === 'function') {
    onFocusOut = (event) => {
      if (container.hidden) return;
      const next = event.relatedTarget;
      if (next && typeof container.contains === 'function' && container.contains(next)) return;
      onDismiss(event);
    };
    container.addEventListener('focusout', onFocusOut);
  }

  return () => {
    if (typeof container.removeEventListener === 'function') {
      container.removeEventListener('keydown', onKeydown);
      if (onFocusOut) container.removeEventListener('focusout', onFocusOut);
    }
  };
}

const inertOwners = new Set();
const inertApplied = new Map();

function isExemptFromInert(el) {
  if (!el || el.nodeType !== 1) return true;
  if (inertOwners.has(el)) return true;
  if (el.id === 'toasts') return true;
  if (el.hasAttribute && el.hasAttribute('data-live-announcer')) return true;
  const tag = el.tagName ? el.tagName.toUpperCase() : '';
  return tag === 'SCRIPT' || tag === 'STYLE' || tag === 'LINK' || tag === 'TEMPLATE';
}

function applyInertToElement(el) {
  if (inertApplied.has(el)) return;
  if (typeof el.inert === 'boolean') {
    const prev = el.inert;
    el.inert = true;
    inertApplied.set(el, { mode: 'inert', prev });
  } else if (typeof el.setAttribute === 'function') {
    const prev = el.getAttribute('aria-hidden');
    el.setAttribute('aria-hidden', 'true');
    inertApplied.set(el, { mode: 'aria-hidden', prev });
  }
}

function removeInertFromElement(el) {
  const record = inertApplied.get(el);
  if (!record) return;
  inertApplied.delete(el);
  if (record.mode === 'inert') {
    el.inert = record.prev;
  } else if (record.prev === null) {
    el.removeAttribute('aria-hidden');
  } else {
    el.setAttribute('aria-hidden', record.prev);
  }
}

function syncBackgroundInert() {
  if (typeof document === 'undefined' || !document.body) return;
  if (inertOwners.size === 0) {
    for (const el of [...inertApplied.keys()]) {
      removeInertFromElement(el);
    }
    return;
  }
  for (const child of [...document.body.children]) {
    if (isExemptFromInert(child)) {
      removeInertFromElement(child);
    } else {
      applyInertToElement(child);
    }
  }
}

export function setBackgroundInert(activeEl, enabled) {
  if (!activeEl) return;
  if (enabled) {
    inertOwners.add(activeEl);
  } else {
    inertOwners.delete(activeEl);
  }
  syncBackgroundInert();
}

function isFirstSummaryOfDetails(el) {
  const parent = el.parentElement;
  if (!parent) return true; // allow minimal test stubs without parentElement
  const parentTag = parent.tagName ? String(parent.tagName).toUpperCase() : '';
  if (parentTag !== 'DETAILS') return false;
  const children = parent.children ? [...parent.children] : [];
  if (!children.length) return true;
  const firstSummary = children.find((child) => child.tagName && String(child.tagName).toUpperCase() === 'SUMMARY');
  return firstSummary === el;
}

function isInsideClosedDetails(el) {
  let node = el.parentElement;
  while (node) {
    const tag = node.tagName ? String(node.tagName).toUpperCase() : '';
    if (tag === 'DETAILS' && !node.open) {
      const children = node.children ? [...node.children] : [];
      const firstSummary = children.find((child) => child.tagName && String(child.tagName).toUpperCase() === 'SUMMARY');
      if (firstSummary !== el) return true;
    }
    node = node.parentElement;
  }
  return false;
}

export function getFocusable(root) {
  if (!root) return [];
  return $$(FOCUSABLE_SELECTOR, root).filter((el) => {
    if (el.disabled) return false;
    if (el.closest && (el.closest('[hidden]') || el.closest('[inert]'))) return false;
    if (el.getAttribute) {
      if (el.getAttribute('aria-hidden') === 'true') return false;
      const rawTabIndex = el.getAttribute('tabindex');
      if (rawTabIndex !== null && rawTabIndex !== undefined && String(rawTabIndex).trim() !== '' && Number(rawTabIndex) < 0) {
        return false;
      }
    }
    const tag = el.tagName ? String(el.tagName).toUpperCase() : '';
    if (tag === 'SUMMARY' && !isFirstSummaryOfDetails(el)) return false;
    if (isInsideClosedDetails(el)) return false;
    return true;
  });
}

export function trapTab(event, container) {
  if (!event || event.key !== 'Tab' || !container) return;
  const focusables = getFocusable(container);
  if (!focusables.length) {
    event.preventDefault();
    if (typeof container.focus === 'function') container.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  if (event.shiftKey) {
    if (active === first || active === container || !container.contains(active)) {
      event.preventDefault();
      last.focus();
    }
  } else if (active === last || !container.contains(active)) {
    event.preventDefault();
    first.focus();
  }
}

export function focusFirst(container, options) {
  if (!container) return null;
  const focusables = getFocusable(container);
  const target = focusables[0] || container;
  if (target && typeof target.focus === 'function') {
    try {
      target.focus(options);
    } catch {
      target.focus();
    }
    return target;
  }
  return null;
}

export function saveFocus() {
  if (typeof document === 'undefined') return null;
  return document.activeElement || null;
}

function isRestorableTarget(el) {
  if (!el || typeof el.focus !== 'function') return false;
  if (el.isConnected === false) return false;
  if (el.hidden || el.disabled) return false;
  if (el.closest && (el.closest('[hidden]') || el.closest('[inert]'))) return false;
  if (el.getAttribute && el.getAttribute('aria-hidden') === 'true') return false;
  if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function' && el.nodeType === 1) {
    try {
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
    } catch {}
  }
  return true;
}

export function restoreFocus(target, fallback = null) {
  if (isRestorableTarget(target)) {
    try {
      target.focus({ preventScroll: true });
    } catch {
      target.focus();
    }
    return true;
  }
  const fb = fallback || (typeof document !== 'undefined' ? $('#view') : null);
  if (fb && typeof fb.focus === 'function' && fb.isConnected !== false) {
    try {
      fb.focus({ preventScroll: true });
    } catch {
      fb.focus();
    }
  }
  return false;
}
