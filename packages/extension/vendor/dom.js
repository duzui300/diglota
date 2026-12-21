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

export const fold = (text) => String(text ?? '').toLowerCase()
  .normalize('NFD').replace(/\p{M}/gu, '');

/* The corpus and the tutor both write light markdown inside prose -- grammar
   notes quote **será** and *volverse*, vocabulary examples quote the lesson.
   Escape first, then re-introduce only the inline tags we intend, so article
   text can never inject markup. */
export function mdInline(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

/* Explanations come back as a handful of `- **Label:** text` lines. Rendered as
   plain text the dashes read as punctuation soup in a narrow panel, so leading
   bullets become actual list rows. */
export function mdBlock(text) {
  return String(text || '').split(/\n+/).map((line) => {
    const trimmed = line.trim();
    if (!trimmed) return '';
    const bullet = trimmed.match(/^[-*]\s+(.*)$/);
    return bullet ? `<div class="li">${mdInline(bullet[1])}</div>` : `<div>${mdInline(trimmed)}</div>`;
  }).join('');
}

export function shortenText(text, max) {
  const value = String(text || '');
  if (value.length <= max) return value;
  return `${value.slice(0, max).replace(/\s+\S*$/, '')}…`;
}

export function hostOf(url) {
  try { return new URL(url).host.replace(/^www\./, ''); } catch { return url; }
}

const announceTimers = { polite: null, assertive: null };

function ensureLiveRegion(politeness) {
  if (typeof document === 'undefined' || !document.body) return null;
  const isAssertive = politeness === 'assertive';
  const id = isAssertive ? 'live-assertive' : 'live-polite';
  let region = document.getElementById(id);
  if (region) return region;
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

export function announce(message, { politeness = 'polite' } = {}) {
  const text = String(message ?? '').trim();
  if (!text) return;
  const level = politeness === 'assertive' ? 'assertive' : 'polite';
  const region = ensureLiveRegion(level);
  if (!region) return;
  if (announceTimers[level] !== null) {
    clearTimeout(announceTimers[level]);
    announceTimers[level] = null;
  }
  // Clear first and reinsert asynchronously so repeated identical messages still announce.
  region.textContent = '';
  const commit = () => {
    announceTimers[level] = null;
    region.textContent = text;
  };
  if (typeof requestAnimationFrame === 'function') {
    announceTimers[level] = setTimeout(() => {
      requestAnimationFrame(commit);
    }, 16);
  } else {
    announceTimers[level] = setTimeout(commit, 16);
  }
}

export function toast(message, kind = '') {
  announce(message, { politeness: kind === 'err' ? 'assertive' : 'polite' });
  const container = $('#toasts');
  if (!container) return;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.append(el);
  setTimeout(() => {
    el.style.opacity = '0';
    setTimeout(() => el.remove(), 250);
  }, kind === 'err' ? 5200 : 2600);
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

/**
 * Clear inline validation error state from a form field and its associated error element.
 */
export function clearFieldError(field, errorEl, { hide = true, clearText = true } = {}) {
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
    if (clearText) errorEl.textContent = '';
    if (hide) errorEl.hidden = true;
  }
}

/**
 * Mark a form field invalid, link its inline error message via `aria-describedby`,
 * optionally focus the field, and automatically clear the invalid state on user input.
 */
export function setFieldError(field, errorEl, message, { focus = true, hideOnClear = true, clearTextOnClear = true } = {}) {
  const text = String(message ?? '').trim();
  if (errorEl) {
    errorEl.textContent = text;
    errorEl.hidden = false;
  }
  if (field) {
    if (typeof field.setAttribute === 'function') {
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
        clearFieldError(field, errorEl, { hide: hideOnClear, clearText: clearTextOnClear });
      };
      fieldErrorClearers.set(field, onEdit);
      field.addEventListener('input', onEdit);
      field.addEventListener('change', onEdit);
    }
    if (focus && typeof field.focus === 'function') {
      field.focus();
    }
  }
}

