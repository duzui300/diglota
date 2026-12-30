/**
 * DOM, formatting, and sanitization helpers.
 */

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export const escapeHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export const escapeRegExp = (text) => String(text ?? '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * Validate external article/source URLs before putting them in <a href>.
 * Blocks javascript:, data:, vbscript:, and malformed URLs.
 */
export function safeHttpUrl(url) {
  const raw = String(url || '').trim();
  if (!raw) return '';
  try {
    const parsed = new URL(raw);
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') ? parsed.href : '';
  } catch {
    return '';
  }
}

export const STRIP_AID_SELECTOR = '.gloss, .sent-play, rt, rp, .reading-aid, .ipa-cue, .aid-inline-bare';

/**
 * Extract plain readable text from a DOM node while stripping inline glosses,
 * sentence play buttons, ruby readings (<rt>/<rp>), and reading/IPA aids.
 */
export function extractPlainText(node) {
  if (!node) return '';
  if (typeof node === 'string') return node.replace(/\s+/g, ' ').trim();
  if (node.nodeType === 3) return String(node.textContent || '').replace(/\s+/g, ' ').trim();
  if (typeof node.cloneNode !== 'function') {
    return String(node.textContent || '').replace(/\s+/g, ' ').trim();
  }
  const clone = node.cloneNode(true);
  if (typeof clone.querySelectorAll === 'function') {
    clone.querySelectorAll(STRIP_AID_SELECTOR).forEach((el) => el.remove());
  }
  return String(clone.textContent || '').replace(/\s+/g, ' ').trim();
}

/**
 * Extract plain text from a browser Selection, stripping ruby annotations and aids.
 */
export function extractSelectionPlainText(selection) {
  if (!selection) return '';
  if (typeof selection.rangeCount === 'number' && selection.rangeCount > 0 && typeof document !== 'undefined') {
    try {
      const container = document.createElement('div');
      for (let i = 0; i < selection.rangeCount; i += 1) {
        container.appendChild(selection.getRangeAt(i).cloneContents());
      }
      return extractPlainText(container);
    } catch {
      // Fall through to selection.toString()
    }
  }
  return String(selection.toString ? selection.toString() : '').replace(/\s+/g, ' ').trim();
}

export const fold = (text) => String(text ?? '').toLowerCase()
  .normalize('NFD').replace(/\p{M}/gu, '');

export function shortenText(text, max) {
  const value = String(text || '');
  if (value.length <= max) return value;
  return `${value.slice(0, max).replace(/\s+\S*$/, '')}…`;
}

export function hostOf(url) {
  try { return new URL(url).host.replace(/^www\./, ''); } catch { return url; }
}

const MAX_ANNOUNCE_QUEUE = 8;
const ANNOUNCE_COMMIT_DELAY_MS = 16;
const ANNOUNCE_SPACING_MS = 50;

function createAnnounceChannel() {
  return {
    queue: [],
    timer: null,
    active: false,
    current: '',
    gen: 0,
  };
}

const announceChannels = {
  polite: createAnnounceChannel(),
  assertive: createAnnounceChannel(),
};

function ensureLiveRegion(politeness) {
  if (typeof document === 'undefined' || !document.body || typeof document.getElementById !== 'function') return null;
  const isAssertive = politeness === 'assertive';
  const id = isAssertive ? 'live-assertive' : 'live-polite';
  let region = document.getElementById(id);
  if (region) return region;
  if (typeof document.createElement !== 'function') return null;
  region = document.createElement('div');
  region.id = id;
  region.className = 'sr-only';
  region.setAttribute('role', isAssertive ? 'alert' : 'status');
  region.setAttribute('aria-live', isAssertive ? 'assertive' : 'polite');
  region.setAttribute('aria-atomic', 'true');
  region.setAttribute('data-live-announcer', isAssertive ? 'assertive' : 'polite');
  document.body.appendChild(region);
  return region;
}

function flushAnnounceChannel(level, text) {
  const channel = announceChannels[level];
  const region = ensureLiveRegion(level);
  if (!region) {
    channel.active = false;
    channel.current = '';
    channel.queue.length = 0;
    channel.timer = null;
    return;
  }
  const gen = channel.gen;
  channel.active = true;
  channel.current = text;
  // Clear first and reinsert asynchronously so repeated identical messages still announce.
  region.textContent = '';

  const commit = () => {
    if (gen !== channel.gen) return;
    channel.timer = null;
    region.textContent = text;
    if (channel.queue.length > 0) {
      channel.timer = setTimeout(() => {
        if (gen !== channel.gen) return;
        channel.timer = null;
        const nextText = channel.queue.shift();
        if (nextText) {
          flushAnnounceChannel(level, nextText);
        } else {
          channel.active = false;
          channel.current = '';
        }
      }, ANNOUNCE_SPACING_MS);
    } else {
      channel.active = false;
      channel.current = '';
    }
  };

  channel.timer = setTimeout(() => {
    if (gen !== channel.gen) return;
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(commit);
    } else {
      commit();
    }
  }, ANNOUNCE_COMMIT_DELAY_MS);
}

export function resetAnnouncer() {
  for (const channel of Object.values(announceChannels)) {
    channel.gen += 1;
    if (channel.timer !== null) {
      clearTimeout(channel.timer);
      channel.timer = null;
    }
    channel.queue.length = 0;
    channel.active = false;
    channel.current = '';
  }
}

export function announce(message, { politeness = 'polite' } = {}) {
  const text = String(message ?? '').trim();
  if (!text) return;
  const level = politeness === 'assertive' ? 'assertive' : 'polite';
  const region = ensureLiveRegion(level);
  if (!region) return;
  const channel = announceChannels[level];
  const lastPending = channel.queue.length
    ? channel.queue[channel.queue.length - 1]
    : (channel.active ? channel.current : '');
  if (lastPending === text) return;
  if (!channel.active) {
    flushAnnounceChannel(level, text);
    return;
  }
  while (channel.queue.length >= MAX_ANNOUNCE_QUEUE) {
    channel.queue.shift();
  }
  channel.queue.push(text);
}

/**
 * Update a visual status banner and optionally announce its message via the
 * permanently mounted `#live-polite` or `#live-assertive` live regions.
 * Pass `politeness: null` to update the banner visually without announcing.
 */
export function setStatusBanner(
  el,
  text,
  { baseClass = 'settings-test-result', kind = '', politeness = 'polite', spokenText = null } = {},
) {
  const displayText = String(text ?? '');
  if (el) {
    el.hidden = false;
    el.className = kind ? `${baseClass} ${kind}` : baseClass;
    el.textContent = displayText;
  }
  const rawSpoken = spokenText !== null ? String(spokenText) : displayText.replace(/^[✓✗]\s*/, '');
  const cleanSpoken = rawSpoken.trim();
  if (cleanSpoken && politeness) {
    announce(cleanSpoken, { politeness });
  }
}

export function prefersReducedMotion() {
  return typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && Boolean(window.matchMedia('(prefers-reduced-motion: reduce)')?.matches);
}

export function scrollIntoViewRespectingMotion(el, options = {}) {
  if (!el || typeof el.scrollIntoView !== 'function') return;
  const opts = options && typeof options === 'object' ? { ...options } : {};
  if (opts.behavior === 'smooth' && prefersReducedMotion()) {
    opts.behavior = 'auto';
  }
  el.scrollIntoView(opts);
}

/**
 * Synchronize `.active` class and `aria-pressed` state across a group of toggle buttons.
 */
export function syncToggleGroup(buttons, isActive) {
  const list = Array.isArray(buttons) ? buttons : [...(buttons || [])];
  list.forEach((btn, index) => {
    if (!btn) return;
    const active = typeof isActive === 'function' ? Boolean(isActive(btn, index)) : btn === isActive;
    if (btn.classList && typeof btn.classList.toggle === 'function') {
      btn.classList.toggle('active', active);
    }
    if (typeof btn.setAttribute === 'function') {
      btn.setAttribute('aria-pressed', String(active));
    }
  });
}

const fieldErrorClearers = new WeakMap();

function mergeDescribedBy(field, errorId) {
  if (!field || !errorId || typeof field.getAttribute !== 'function' || typeof field.setAttribute !== 'function') return;
  const existing = String(field.getAttribute('aria-describedby') || '').trim();
  const tokens = existing ? existing.split(/\s+/).filter(Boolean) : [];
  if (!tokens.includes(errorId)) {
    tokens.push(errorId);
    field.setAttribute('aria-describedby', tokens.join(' '));
  }
}

function removeDescribedBy(field, errorId) {
  if (!field || !errorId || typeof field.getAttribute !== 'function') return;
  const existing = String(field.getAttribute('aria-describedby') || '').trim();
  if (!existing) return;
  const tokens = existing.split(/\s+/).filter((token) => token && token !== errorId);
  if (tokens.length && typeof field.setAttribute === 'function') {
    field.setAttribute('aria-describedby', tokens.join(' '));
  } else if (typeof field.removeAttribute === 'function') {
    field.removeAttribute('aria-describedby');
  }
}

function normalizeClassTokens(classes) {
  if (!classes) return [];
  const raw = Array.isArray(classes) ? classes : [classes];
  return raw
    .flatMap((item) => String(item || '').trim().split(/\s+/))
    .filter(Boolean);
}

function addElementClasses(el, classes) {
  const tokens = normalizeClassTokens(classes);
  if (!el || !tokens.length) return;
  if (el.classList && typeof el.classList.add === 'function') {
    el.classList.add(...tokens);
    return;
  }
  if (typeof el.className === 'string') {
    const existing = el.className.trim().split(/\s+/).filter(Boolean);
    for (const token of tokens) {
      if (!existing.includes(token)) existing.push(token);
    }
    el.className = existing.join(' ');
  }
}

function removeElementClasses(el, classes) {
  const tokens = normalizeClassTokens(classes);
  if (!el || !tokens.length) return;
  if (el.classList && typeof el.classList.remove === 'function') {
    el.classList.remove(...tokens);
    return;
  }
  if (typeof el.className === 'string') {
    const removeSet = new Set(tokens);
    el.className = el.className
      .trim()
      .split(/\s+/)
      .filter((token) => token && !removeSet.has(token))
      .join(' ');
  }
}

/**
 * Clear inline validation error state from a form field and its associated error element.
 */
export function clearFieldError(
  field,
  errorEl,
  { hide = true, clearText = true, errorClass = '', clearClasses = null } = {},
) {
  const errorId = errorEl && errorEl.id ? String(errorEl.id) : '';
  if (field) {
    if (typeof field.removeAttribute === 'function') {
      field.removeAttribute('aria-invalid');
    }
    if (errorId) {
      removeDescribedBy(field, errorId);
    }
    const prev = fieldErrorClearers.get(field);
    if (prev && typeof field.removeEventListener === 'function') {
      field.removeEventListener('input', prev);
      field.removeEventListener('change', prev);
    }
    fieldErrorClearers.delete(field);
  }
  if (errorEl) {
    removeElementClasses(errorEl, clearClasses ?? errorClass);
    if (clearText) errorEl.textContent = '';
    if (hide) errorEl.hidden = true;
  }
}

const ARIA_INVALID_ROLES = new Set([
  'application',
  'checkbox',
  'combobox',
  'gridcell',
  'listbox',
  'radiogroup',
  'slider',
  'spinbutton',
  'textbox',
  'tree',
  'treegrid',
]);

function supportsAriaInvalid(el) {
  if (!el) return false;
  const tag = el.tagName ? String(el.tagName).toUpperCase() : '';
  const role = typeof el.getAttribute === 'function'
    ? String(el.getAttribute('role') || '').trim().toLowerCase()
    : '';
  if (role) return ARIA_INVALID_ROLES.has(role);
  return tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA' || !tag;
}

/**
 * Mark a form field invalid, link its inline error message via `aria-describedby`,
 * optionally announce the error via the shared live region, optionally focus the
 * field, and automatically clear the invalid state on user input.
 */
export function setFieldError(
  field,
  errorEl,
  message,
  {
    focus = true,
    hideOnClear = true,
    clearTextOnClear = true,
    politeness = 'assertive',
    errorClass = '',
    clearClasses = null,
  } = {},
) {
  const text = String(message ?? '').trim();
  const classesToClear = clearClasses ?? errorClass;
  if (errorEl) {
    addElementClasses(errorEl, errorClass);
    errorEl.textContent = text;
    errorEl.hidden = false;
  }
  if (field) {
    if (typeof field.setAttribute === 'function' && supportsAriaInvalid(field)) {
      field.setAttribute('aria-invalid', 'true');
    }
    if (errorEl && errorEl.id) {
      mergeDescribedBy(field, String(errorEl.id));
    }
    const prev = fieldErrorClearers.get(field);
    if (prev && typeof field.removeEventListener === 'function') {
      field.removeEventListener('input', prev);
      field.removeEventListener('change', prev);
    }
    if (typeof field.addEventListener === 'function') {
      const onEdit = () => {
        clearFieldError(field, errorEl, {
          hide: hideOnClear,
          clearText: clearTextOnClear,
          clearClasses: classesToClear,
        });
      };
      fieldErrorClearers.set(field, onEdit);
      field.addEventListener('input', onEdit);
      field.addEventListener('change', onEdit);
    }
    if (focus && typeof field.focus === 'function') {
      field.focus();
    }
  }
  if (text && politeness) {
    announce(text, { politeness });
  }
}

const IME_COMPOSITION_END_GRACE_MS = 30;
const imeStateByDocument = new WeakMap();

/**
 * Idempotently attach document-level compositionstart/compositionend listeners
 * so active IME composition and Safari's post-compositionend confirming Enter
 * keydown can be detected reliably across all keydown handlers.
 */
export function initImeTracking(doc = typeof document !== 'undefined' ? document : null) {
  if (!doc || typeof doc !== 'object') return null;
  const existing = imeStateByDocument.get(doc);
  if (existing) return existing;
  const state = {
    composing: false,
    lastCompositionEndAt: -Infinity,
    graceConsumedEvent: null,
  };
  imeStateByDocument.set(doc, state);
  if (typeof doc.addEventListener === 'function') {
    doc.addEventListener('compositionstart', () => {
      state.composing = true;
      state.lastCompositionEndAt = -Infinity;
      state.graceConsumedEvent = null;
    }, true);
    doc.addEventListener('compositionend', () => {
      state.composing = false;
      state.lastCompositionEndAt = Date.now();
      state.graceConsumedEvent = null;
    }, true);
  }
  return state;
}

if (typeof document !== 'undefined') {
  initImeTracking(document);
}

/**
 * Return true when a keydown event is part of an active CJK/IME composition
 * session, including legacy keyCode/which 229, key === 'Process', active
 * document compositionstart state, and Safari's post-compositionend confirming
 * Enter keydown within a tight grace window.
 */
export function isImeComposing(event) {
  if (!event || typeof event !== 'object') return false;
  const state = initImeTracking();
  if (
    event.isComposing === true
    || event.keyCode === 229
    || event.which === 229
    || event.key === 'Process'
  ) {
    return true;
  }
  if (!state) return false;
  if (state.composing) return true;
  const isEnter = event.key === 'Enter' || event.keyCode === 13 || event.which === 13;
  if (
    isEnter
    && Number.isFinite(state.lastCompositionEndAt)
    && (Date.now() - state.lastCompositionEndAt) <= IME_COMPOSITION_END_GRACE_MS
  ) {
    if (state.graceConsumedEvent === event) return true;
    if (state.graceConsumedEvent === null) {
      state.graceConsumedEvent = event;
      return true;
    }
  }
  return false;
}


